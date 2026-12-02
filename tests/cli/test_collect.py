"""Testes end-to-end e de tratamento de erros para emr_instances.cli.collect."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from botocore.exceptions import BotoCoreError, ClientError

from emr_instances import collector
from emr_instances.aws import AwsClients
from emr_instances.cli import collect
from emr_instances.errors import (
    CoverageError,
    EmrInstancesError,
    SourceFetchError,
    SourceFormatError,
)
from emr_instances.schema import load_schema, validate_payload
from emr_instances.sources.yarn import YARN_DOC_URL

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)


class _Clock:
    @staticmethod
    def now(_tz: tzinfo | None = None) -> datetime:
        return NOW


YARN_DOC = """**m5.large**

| Configuration option | Default value | With HBase installed |
| --- | --- | --- |
| yarn.scheduler.minimum-allocation-mb | 1 | 1 |
| yarn.scheduler.maximum-allocation-mb | 6144 | 3072 |
| yarn.nodemanager.resource.memory-mb | 6144 | 3072 |
"""


def _mock_world() -> tuple[AwsClients, MagicMock]:
    mock_emr = MagicMock()
    mock_emr.list_release_labels.return_value = {
        "ReleaseLabels": ["emr-7.0.0", "emr-7.14.0", "emr-8.0.0-beta"],
    }
    mock_emr.list_supported_instance_types.return_value = {
        "SupportedInstanceTypes": [
            {
                "Type": "m5.large",
                "VCPU": 2,
                "MemoryGB": 8.0,
                "Architecture": "x86_64",
                "EbsStorageOnly": True,
                "Is64BitsOnly": True,
            }
        ],
        "Marker": None,
    }

    spot_entries: list[dict[str, Any]] = [
        {
            "InstanceType": "m5.large",
            "SpotPrice": "0.048",
            "AvailabilityZone": "sa-east-1a",
            "AvailabilityZoneId": "sae1-az3",
            "Timestamp": NOW - timedelta(days=2),
        },
        {
            "InstanceType": "m5.large",
            "SpotPrice": "0.050",
            "AvailabilityZone": "sa-east-1b",
            "AvailabilityZoneId": "sae1-az1",
            "Timestamp": NOW - timedelta(days=2),
        },
    ]

    ec2_pages: dict[str, list[dict[str, object]]] = {
        "describe_instance_types": [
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
        ],
        "describe_instance_type_offerings": [
            {
                "InstanceTypeOfferings": [
                    {"InstanceType": "m5.large", "Location": "sa-east-1a"},
                    {"InstanceType": "m5.large", "Location": "sa-east-1b"},
                ]
            }
        ],
    }

    def ec2_paginator(operation: str) -> MagicMock:
        paginator = MagicMock()
        if operation == "describe_spot_price_history":

            def spot_paginate(**kwargs: Any) -> list[dict[str, Any]]:
                az = kwargs.get("AvailabilityZone")
                rows = (
                    [e for e in spot_entries if e["AvailabilityZone"] == az]
                    if az is not None
                    else spot_entries
                )
                return [{"SpotPriceHistory": rows}]

            paginator.paginate.side_effect = spot_paginate
        else:
            paginator.paginate.return_value = ec2_pages[operation]
        return paginator

    mock_ec2 = MagicMock()
    mock_ec2.get_paginator.side_effect = ec2_paginator
    mock_ec2.describe_availability_zones.return_value = {
        "AvailabilityZones": [
            {"ZoneName": "sa-east-1a", "ZoneId": "sae1-az3"},
            {"ZoneName": "sa-east-1b", "ZoneId": "sae1-az1"},
        ]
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
                "sku.TERM1": {
                    "priceDimensions": {
                        "dim1": {"unit": "Hrs", "pricePerUnit": {"USD": "0.024"}}
                    }
                }
            }
        },
    }
    ec2_product = {
        "product": {
            "attributes": {
                "instanceType": "m5.large",
                "locationType": "AWS Region",
                "physicalProcessor": "Intel Xeon Platinum 8175",
                "instanceFamily": "General purpose",
                "normalizationSizeFactor": "4",
            }
        },
        "terms": {
            "OnDemand": {
                "sku.TERM1": {
                    "priceDimensions": {
                        "dim1": {"unit": "Hrs", "pricePerUnit": {"USD": "0.096"}}
                    }
                }
            }
        },
    }
    gp3_product = {
        "product": {"attributes": {"volumeApiName": "gp3"}},
        "terms": {
            "OnDemand": {
                "sku.TERM1": {
                    "priceDimensions": {
                        "dim1": {"unit": "GB-Mo", "pricePerUnit": {"USD": "0.152"}}
                    }
                }
            }
        },
    }

    def pricing_pages(**kwargs: object) -> list[dict[str, list[str]]]:
        if kwargs["ServiceCode"] == "ElasticMapReduce":
            return [{"PriceList": [json.dumps(emr_product)]}]
        filters = kwargs.get("Filters")
        if isinstance(filters, list) and any(
            isinstance(f, dict) and f.get("Field") == "volumeApiName" for f in filters
        ):
            return [{"PriceList": [json.dumps(gp3_product)]}]
        return [{"PriceList": [json.dumps(ec2_product)]}]

    mock_pricing = MagicMock()
    pricing_paginator = MagicMock()
    pricing_paginator.paginate.side_effect = pricing_pages
    mock_pricing.get_paginator.return_value = pricing_paginator

    session = MagicMock(spec=requests.Session)
    session.__enter__.return_value = session
    advisor_resp = MagicMock()
    advisor_resp.json.return_value = {
        "spot_advisor": {"sa-east-1": {"Linux": {"m5.large": {"s": 50, "r": 2}}}}
    }
    yarn_resp = MagicMock()
    yarn_resp.text = YARN_DOC
    session.get.side_effect = lambda url, **_kw: (
        yarn_resp if url == YARN_DOC_URL else advisor_resp
    )

    return AwsClients(emr=mock_emr, ec2=mock_ec2, pricing=mock_pricing), session


def test_main_dump_schema_arquivo_e_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--dump-schema` exporta o Schema v4 sem chamar AWS."""
    out = tmp_path / "instances.schema.json"
    collect.main(["--dump-schema", str(out)])
    assert json.loads(out.read_text(encoding="utf-8")) == load_schema()

    collect.main(["--dump-schema", "-"])
    captured = capsys.readouterr()
    assert json.loads(captured.out) == load_schema()

    blocker = tmp_path / "arquivo-regular"
    blocker.write_text("bloqueio", encoding="utf-8")
    with pytest.raises(SystemExit) as exit_info:
        collect.main(["--dump-schema", str(blocker / "schema.json")])
    assert exit_info.value.code == 1


def test_main_smoke_schema_v4_e_skip_if_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Smoke test v4: gera payload, valida JSON Schema e testa --skip-if-unchanged."""
    clients, session = _mock_world()
    monkeypatch.setattr(collect, "build_clients", lambda _cfg: clients)
    monkeypatch.setattr(collector, "datetime", _Clock)

    output = tmp_path / "instances_sa-east-1.json"
    summary = tmp_path / "summary.md"

    with patch("emr_instances.collector.build_http_session", return_value=session):
        collect.main(
            [
                "--output",
                str(output),
                "--summary-markdown",
                str(summary),
            ]
        )

    payload = json.loads(output.read_text(encoding="utf-8"))
    validate_payload(payload)

    assert payload["schema_version"] == 4
    assert payload["release_label"] == "emr-7.14.0"
    assert payload["ebs_gp3_usd_per_gb_month"] == 0.152
    assert payload["az_map"] == {"sa-east-1b": "sae1-az1", "sa-east-1a": "sae1-az3"}

    record = payload["instances"][0]
    assert record["static"]["instance_family"] == "m5"
    assert record["static"]["family_generation"] == 5
    assert record["static"]["instance_size"] == "large"
    assert record["static"]["smt_enabled"] is True
    assert record["static"]["availability_zones"] == [
        {"az": "sa-east-1b", "az_id": "sae1-az1"},
        {"az": "sa-east-1a", "az_id": "sae1-az3"},
    ]
    assert record["derived"]["total_spot_usd_hour"] == 0.072
    assert record["derived"]["total_spot_usd_per_core_hour"] == 0.072
    assert record["derived"]["spot_az_spread_percent"] == 4.2
    assert summary.read_text(encoding="utf-8").startswith("## EMR Instances")

    output2 = tmp_path / "out_skipped.json"
    with patch("emr_instances.collector.build_http_session", return_value=session):
        collect.main(
            [
                "--output",
                str(output2),
                "--compare-with",
                str(output),
                "--skip-if-unchanged",
            ]
        )
    assert not output2.exists()


@pytest.mark.parametrize(
    "erro",
    [
        CoverageError("Proporção sem padrões de YARN excede o limite"),
        SourceFormatError("Coluna inesperada"),
        SourceFetchError("HTTP 503"),
        ClientError({"Error": {"Code": "Throttling", "Message": "rate"}}, "Op"),
        BotoCoreError(),
        RuntimeError("falha inesperada"),
    ],
)
def test_main_erros_saem_com_codigo_1_sem_gravar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    erro: Exception,
) -> None:
    def falha(*_args: object, **_kwargs: object) -> None:
        raise erro

    monkeypatch.setattr(
        collect,
        "build_clients",
        lambda _cfg: AwsClients(MagicMock(), MagicMock(), MagicMock()),
    )
    monkeypatch.setattr(collect, "collect_catalog", falha)
    output = tmp_path / "out.json"

    with pytest.raises(SystemExit) as exit_info:
        collect.main(["--release-label", "emr-7.14.0", "--output", str(output)])

    assert exit_info.value.code == 1
    assert not output.exists()
    assert isinstance(erro, (EmrInstancesError, ClientError, BotoCoreError, Exception))


def test_main_configuracao_invalida_sai_com_codigo_2() -> None:
    with pytest.raises(SystemExit) as exit_info:
        collect.main(["--spot-days", "0"])
    assert exit_info.value.code == 2
