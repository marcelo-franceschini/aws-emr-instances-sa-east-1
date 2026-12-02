"""Testes do JSON Schema v4 oficial, dump_schema e validação em runtime."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from emr_instances.derived import build_derived
from emr_instances.errors import SchemaValidationError, StorageError
from emr_instances.models import Payload, PricingSpec, StaticSpec, YarnDefaults
from emr_instances.schema import dump_schema, load_schema, schema_text, validate_payload


def _sample_payload() -> Payload:
    static: StaticSpec = {
        "instance_family": "r8gd",
        "family_generation": 8,
        "instance_size": "4xlarge",
        "vcpu": 16,
        "cores": 16,
        "threads_per_core": 1,
        "smt_enabled": False,
        "memory_gb_emr": 122.0,
        "memory_gb_hardware": 128.0,
        "architecture": "arm64",
        "processor_manufacturer": "AWS",
        "processor_name": "AWS Graviton4 Processor",
        "clock_ghz_sustained": 2.8,
        "family_category": "Memory optimized",
        "family_id_emr": "HI_MEM_CURRENT_GEN",
        "emr_ebs_storage_only": False,
        "emr_is_64_bits_only": True,
        "current_generation": True,
        "bare_metal": False,
        "hypervisor": "nitro",
        "burstable_performance": False,
        "normalization_factor": 32,
        "supports_spot": True,
        "availability_zones": [
            {"az": "sa-east-1b", "az_id": "sae1-az1"},
            {"az": "sa-east-1a", "az_id": "sae1-az3"},
        ],
        "storage": {
            "ebs_only": False,
            "local_nvme_ssd": True,
            "total_gb": 950,
            "nvme": "required",
            "disks": [{"count": 1, "size_gb": 950, "type": "ssd"}],
        },
        "ebs": {
            "baseline_mbps": 5000,
            "maximum_mbps": 10000,
            "baseline_iops": 20000,
            "maximum_iops": 40000,
            "burstable": True,
            "nvme": "required",
            "optimized_by_default": True,
        },
        "network": {
            "baseline_gbps": 7.5,
            "peak_gbps": 15.0,
            "burstable": True,
            "max_interfaces": 8,
            "ena": "required",
            "efa": False,
        },
        "gpu": None,
    }
    pricing: PricingSpec = {
        "as_of": "2026-10-29T11:21:27+00:00",
        "on_demand_usd_hour": 1.8616,
        "emr_fee_usd_hour": 0.29392,
        "spot": {"usd_hour": 0.7475, "az": "sa-east-1a", "az_id": "sae1-az3"},
        "spot_by_az": [
            {
                "az": "sa-east-1b",
                "az_id": "sae1-az1",
                "current_usd_hour": 0.90,
                "window_days": 30,
                "observed_days": 30.0,
                "min_usd_hour": 0.80,
                "mean_usd_hour": 0.85,
                "median_usd_hour": 0.84,
                "p95_usd_hour": 0.95,
                "max_usd_hour": 1.00,
                "stddev_usd_hour": 0.05,
                "mean_7d_usd_hour": 0.88,
                "p95_7d_usd_hour": 0.96,
                "price_changes": 10,
            },
            {
                "az": "sa-east-1a",
                "az_id": "sae1-az3",
                "current_usd_hour": 0.7475,
                "window_days": 30,
                "observed_days": 30.0,
                "min_usd_hour": 0.6446,
                "mean_usd_hour": 0.731311,
                "median_usd_hour": 0.6789,
                "p95_usd_hour": 0.9506,
                "max_usd_hour": 1.0172,
                "stddev_usd_hour": 0.097664,
                "mean_7d_usd_hour": 0.74,
                "p95_7d_usd_hour": 0.90,
                "price_changes": 12,
            },
        ],
        "spot_interruption": {"savings_percent": 46, "interruption_rate": 4},
    }
    yarn: YarnDefaults = {
        "nodemanager_memory_mb": 116736,
        "scheduler_max_allocation_mb": 116736,
        "scheduler_min_allocation_mb": 1,
    }
    return {
        "region": "sa-east-1",
        "release_label": "emr-7.14.0",
        "schema_version": 4,
        "generated_at": "2026-10-29T11:22:54+00:00",
        "az_map": {"sa-east-1b": "sae1-az1", "sa-east-1a": "sae1-az3"},
        "ebs_gp3_usd_per_gb_month": 0.152,
        "instance_count": 1,
        "instances": [
            {
                "instance_type": "r8gd.4xlarge",
                "static": static,
                "pricing": pricing,
                "emr_yarn": yarn,
                "derived": build_derived(static, pricing, yarn),
            }
        ],
    }


def test_schema_e_valido_draft_2020_12() -> None:
    """O arquivo de schema canônico satisfaz o meta-schema Draft 2020-12."""
    Draft202012Validator.check_schema(load_schema())


def test_dump_schema_exporta_json_identico_ao_embutido(tmp_path: Path) -> None:
    out = tmp_path / "nested" / "instances.schema.json"
    dump_schema(out)
    assert json.loads(out.read_text(encoding="utf-8")) == load_schema()
    assert out.read_text(encoding="utf-8").strip() == schema_text().strip()

    blocker = tmp_path / "arquivo-regular"
    blocker.write_text("bloqueio", encoding="utf-8")
    with pytest.raises(StorageError):
        dump_schema(blocker / "schema.json")


def test_validate_payload_valido() -> None:
    validate_payload(_sample_payload())


def test_validate_payload_rejeita_campo_extra_e_faixa_invalida() -> None:
    bad: dict[str, object] = dict(_sample_payload())
    bad["campo_inesperado"] = True
    with pytest.raises(SchemaValidationError, match="campo_inesperado"):
        validate_payload(bad)

    payload = _sample_payload()
    interruption = payload["instances"][0]["pricing"]["spot_interruption"]
    assert interruption is not None
    interruption["interruption_rate"] = 9
    with pytest.raises(SchemaValidationError, match="interruption_rate"):
        validate_payload(payload)


def test_readme_exemplo_json_valido_no_schema_v4() -> None:
    """Garante que o exemplo `InstanceRecord` no README.md nunca fique defasado."""
    readme_path = Path(__file__).resolve().parent.parent / "README.md"
    readme = readme_path.read_text(encoding="utf-8")
    match = re.search(
        r"### Exemplo de registro.*?\n```json\n(.*?)\n```", readme, re.DOTALL
    )
    assert match is not None, "Bloco JSON de exemplo ausente em README.md"
    record = json.loads(match.group(1))
    envelope: dict[str, object] = {
        "region": "sa-east-1",
        "release_label": "emr-7.14.0",
        "schema_version": 4,
        "generated_at": "2026-10-29T11:22:54+00:00",
        "az_map": {
            "sa-east-1a": "sae1-az1",
            "sa-east-1b": "sae1-az2",
            "sa-east-1c": "sae1-az3",
        },
        "ebs_gp3_usd_per_gb_month": 0.152,
        "instance_count": 1,
        "instances": [record],
    }
    validate_payload(envelope)
