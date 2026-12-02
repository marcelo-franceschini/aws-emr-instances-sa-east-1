"""Testes para emr_instances.collector (orquestração paralela, join e payload)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from emr_instances.aws import AwsClients
from emr_instances.collector import (
    CollectedSources,
    build_payload,
    build_records,
    collect_catalog,
    collect_records,
)
from emr_instances.config import CollectConfig
from emr_instances.errors import SourceFetchError
from emr_instances.models import HardwareSpec, SpotAzStats, YarnDefaults
from emr_instances.sources.ec2 import empty_hardware
from emr_instances.sources.yarn import YARN_DOC_URL

AS_OF = "2026-10-29T09:00:00+00:00"
NOW = datetime(2026, 10, 29, 9, 0, tzinfo=UTC)

ZONE_IDS = {
    "sa-east-1a": "sae1-az3",
    "sa-east-1b": "sae1-az1",
    "sa-east-1c": "sae1-az2",
}


def _hardware() -> HardwareSpec:
    hw = empty_hardware()
    hw.update(
        {
            "vcpu": 16,
            "cores": 16,
            "threads_per_core": 1,
            "smt_enabled": False,
            "memory_gb_hardware": 128.0,
            "architecture": "arm64",
            "processor_manufacturer": "AWS",
            "clock_ghz_sustained": 2.8,
            "current_generation": True,
            "bare_metal": False,
            "hypervisor": "nitro",
            "burstable_performance": False,
            "supports_spot": True,
        }
    )
    hw["ebs"] = {
        "baseline_mbps": 5000,
        "maximum_mbps": 10000,
        "baseline_iops": 20000,
        "maximum_iops": 40000,
        "burstable": True,
        "nvme": "required",
    }
    return hw


def test_build_records_pareia_azs_ordenadas_por_az_id_e_popula_novos_campos() -> None:
    stats: SpotAzStats = {
        "az": "sa-east-1c",
        "az_id": "sae1-az2",
        "current_usd_hour": 1.1793,
        "window_days": 30,
        "observed_days": 30.0,
        "min_usd_hour": 1.1,
        "mean_usd_hour": 1.2,
        "median_usd_hour": 1.19,
        "p95_usd_hour": 1.3,
        "max_usd_hour": 1.4,
        "stddev_usd_hour": 0.06,
        "mean_7d_usd_hour": 1.26,
        "p95_7d_usd_hour": 1.32,
        "price_changes": 12,
    }
    yarn: YarnDefaults = {
        "nodemanager_memory_mb": 114688,
        "scheduler_max_allocation_mb": 114688,
        "scheduler_min_allocation_mb": 1,
    }
    sources = CollectedSources(
        instances=[
            {
                "Type": "r8gd.4xlarge",
                "MemoryGB": 122.0,
                "InstanceFamilyId": "HI_MEM_CURRENT_GEN",
                "EbsOptimizedByDefault": True,
                "EbsStorageOnly": False,
                "Is64BitsOnly": True,
            },
            {"Type": "c5.xlarge", "MemoryGB": 8.0},
        ],
        hardware={"r8gd.4xlarge": _hardware(), "m6in.large": _hardware()},
        zones={"r8gd.4xlarge": ["sa-east-1a", "sa-east-1b", "sa-east-1c"]},
        products={
            "r8gd.4xlarge": {
                "usd_hour": 1.8616,
                "processor_name": "AWS Graviton4 Processor",
                "family_category": "Memory optimized",
                "normalization_factor": 32,
            }
        },
        fees={"r8gd.4xlarge": 0.4},
        spot={
            "r8gd.4xlarge": {
                "usd_hour": 1.1793,
                "az": "sa-east-1c",
                "az_id": "sae1-az2",
            }
        },
        spot_stats={"r8gd.4xlarge": [stats]},
        interruption={"r8gd.4xlarge": {"savings_percent": 46, "interruption_rate": 4}},
        yarn={"r8gd.4xlarge": yarn},
        zone_ids=ZONE_IDS,
    )

    records = build_records(sources, AS_OF)
    assert [r["instance_type"] for r in records] == ["c5.xlarge", "r8gd.4xlarge"]

    r8gd = records[1]
    assert r8gd["static"]["instance_family"] == "r8gd"
    assert r8gd["static"]["family_generation"] == 8
    assert r8gd["static"]["instance_size"] == "4xlarge"
    assert r8gd["static"]["smt_enabled"] is False
    assert r8gd["static"]["emr_ebs_storage_only"] is False
    assert r8gd["static"]["emr_is_64_bits_only"] is True
    assert r8gd["static"]["availability_zones"] == [
        {"az": "sa-east-1b", "az_id": "sae1-az1"},
        {"az": "sa-east-1c", "az_id": "sae1-az2"},
        {"az": "sa-east-1a", "az_id": "sae1-az3"},
    ]
    assert r8gd["derived"]["total_spot_usd_hour"] == 1.5793
    assert r8gd["derived"]["total_spot_p95_usd_per_core_hour"] == round(1.7 / 16, 6)
    assert r8gd["derived"]["spot_trend_7d_vs_30d_ratio"] == 1.05


def _mock_clients_and_session() -> tuple[AwsClients, MagicMock]:
    mock_emr = MagicMock()
    mock_emr.list_supported_instance_types.return_value = {
        "SupportedInstanceTypes": [{"Type": "m5.large", "MemoryGB": 8.0}],
        "Marker": None,
    }

    spot_entries: list[dict[str, Any]] = [
        {
            "InstanceType": "m5.large",
            "SpotPrice": "0.048",
            "AvailabilityZone": "sa-east-1a",
            "AvailabilityZoneId": "sae1-az3",
            "Timestamp": NOW - timedelta(days=1),
        },
        {
            "InstanceType": "m5.large",
            "SpotPrice": "0.052",
            "AvailabilityZone": "sa-east-1b",
            "AvailabilityZoneId": "sae1-az1",
            "Timestamp": NOW - timedelta(days=1),
        },
    ]

    def ec2_paginator(op: str) -> MagicMock:
        p = MagicMock()
        if op == "describe_spot_price_history":

            def spot_paginate(**kwargs: Any) -> list[dict[str, Any]]:
                az = kwargs.get("AvailabilityZone")
                rows = (
                    [e for e in spot_entries if e["AvailabilityZone"] == az]
                    if az is not None
                    else spot_entries
                )
                return [{"SpotPriceHistory": rows}]

            p.paginate.side_effect = spot_paginate
        elif op == "describe_instance_types":
            p.paginate.return_value = [
                {
                    "InstanceTypes": [
                        {
                            "InstanceType": "m5.large",
                            "VCpuInfo": {
                                "DefaultVCpus": 2,
                                "DefaultCores": 1,
                                "DefaultThreadsPerCore": 2,
                            },
                            "MemoryInfo": {"SizeInMiB": 8192},
                            "ProcessorInfo": {"SupportedArchitectures": ["x86_64"]},
                            "SupportedUsageClasses": ["on-demand", "spot"],
                            "InstanceStorageSupported": False,
                        }
                    ]
                }
            ]
        elif op == "describe_instance_type_offerings":
            p.paginate.return_value = [
                {
                    "InstanceTypeOfferings": [
                        {"InstanceType": "m5.large", "Location": "sa-east-1a"},
                        {"InstanceType": "m5.large", "Location": "sa-east-1b"},
                    ]
                }
            ]
        return p

    mock_ec2 = MagicMock()
    mock_ec2.get_paginator.side_effect = ec2_paginator
    mock_ec2.describe_availability_zones.return_value = {
        "AvailabilityZones": [
            {"ZoneName": "sa-east-1a", "ZoneId": "sae1-az3"},
            {"ZoneName": "sa-east-1b", "ZoneId": "sae1-az1"},
        ]
    }

    ec2_product = {
        "product": {
            "attributes": {
                "instanceType": "m5.large",
                "locationType": "AWS Region",
                "normalizationSizeFactor": "4",
            }
        },
        "terms": {
            "OnDemand": {
                "t": {
                    "priceDimensions": {
                        "d": {"unit": "Hrs", "pricePerUnit": {"USD": "0.096"}}
                    }
                }
            }
        },
    }
    emr_product = {
        "product": {
            "attributes": {
                "instanceType": "m5.large",
                "softwareType": "EMR",
                "locationType": "AWS Region",
            }
        },
        "terms": {
            "OnDemand": {
                "t": {
                    "priceDimensions": {
                        "d": {"unit": "Hrs", "pricePerUnit": {"USD": "0.024"}}
                    }
                }
            }
        },
    }
    gp3_product = {
        "product": {"attributes": {"volumeApiName": "gp3"}},
        "terms": {
            "OnDemand": {
                "t": {
                    "priceDimensions": {
                        "d": {"unit": "GB-Mo", "pricePerUnit": {"USD": "0.152"}}
                    }
                }
            }
        },
    }

    def pricing_pages(**kwargs: object) -> list[dict[str, list[str]]]:
        if kwargs["ServiceCode"] == "ElasticMapReduce":
            return [{"PriceList": [json.dumps(emr_product)]}]
        filters = kwargs.get("Filters")
        is_storage = isinstance(filters, list) and any(
            isinstance(f, dict) and f.get("Field") == "volumeApiName" for f in filters
        )
        offer = gp3_product if is_storage else ec2_product
        return [{"PriceList": [json.dumps(offer)]}]

    mock_pricing = MagicMock()
    pricing_pag = MagicMock()
    pricing_pag.paginate.side_effect = pricing_pages
    mock_pricing.get_paginator.return_value = pricing_pag

    session = MagicMock(spec=requests.Session)
    session.__enter__.return_value = session
    yarn_resp = MagicMock()
    yarn_resp.text = (
        "**m5.large**\n\n"
        "| Configuration option | Default value |\n"
        "| --- | --- |\n"
        "| yarn.nodemanager.resource.memory-mb | 6144 |\n"
    )
    advisor_resp = MagicMock()
    advisor_resp.json.return_value = {
        "spot_advisor": {"sa-east-1": {"Linux": {"m5.large": {"s": 50, "r": 2}}}}
    }
    session.get.side_effect = lambda url, **_kw: (
        yarn_resp if url == YARN_DOC_URL else advisor_resp
    )

    return AwsClients(emr=mock_emr, ec2=mock_ec2, pricing=mock_pricing), session


def test_collect_catalog_paralelo_sessao_por_worker_e_build_payload() -> None:
    """Executa fontes em paralelo com sessão isolada por worker e monta envelope v4."""
    clients, session = _mock_clients_and_session()

    result = collect_catalog(
        clients,
        "emr-7.14.0",
        config=CollectConfig(max_workers=4),
        now=NOW,
        session=session,
    )

    assert len(result.records) == 1
    assert result.az_map == {"sa-east-1b": "sae1-az1", "sa-east-1a": "sae1-az3"}
    assert result.ebs_gp3_usd_per_gb_month == 0.152
    assert len(result.durations_seconds) == 10
    # Spot foi particionado por AZ e trouxe ambas as AZs
    assert len(result.records[0]["pricing"]["spot_by_az"]) == 2

    payload = build_payload(
        "emr-7.14.0",
        result.records,
        region="sa-east-1",
        az_map=result.az_map,
        ebs_gp3_usd_per_gb_month=result.ebs_gp3_usd_per_gb_month,
    )
    assert payload["schema_version"] == 4
    assert payload["ebs_gp3_usd_per_gb_month"] == 0.152
    assert payload["az_map"] == {"sa-east-1b": "sae1-az1", "sa-east-1a": "sae1-az3"}

    # Sem `session` injetada, cria 1 sessão dedicada por worker HTTP (yarn + advisor)
    with patch(
        "emr_instances.collector.build_http_session", return_value=session
    ) as build_sess:
        recs = collect_records(clients.emr, clients.ec2, clients.pricing, "emr-7.14.0")
    assert len(recs) == 1
    assert build_sess.call_count == 2


def test_collect_catalog_fail_fast_propaga_erro_de_worker() -> None:
    """Erro em uma fonte cancela pendentes e propaga imediatamente."""
    clients, session = _mock_clients_and_session()
    session.get.side_effect = requests.ConnectionError("docs offline")

    with pytest.raises(SourceFetchError):
        collect_catalog(
            clients,
            "emr-7.14.0",
            config=CollectConfig(max_workers=4),
            now=NOW,
            session=session,
        )
