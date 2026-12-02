"""Testes para emr_instances.storage (escrita atômica, UTF-8 real e erros de I/O)."""

from __future__ import annotations

from pathlib import Path

import pytest

from emr_instances.derived import build_derived
from emr_instances.errors import StorageError
from emr_instances.models import Payload, PricingSpec, StaticSpec
from emr_instances.storage import read_payload, write_output, write_summary_markdown


def _payload() -> Payload:
    """Payload com acentuação UTF-8 real para testar `ensure_ascii=False`."""
    static: StaticSpec = {
        "instance_family": "m5",
        "family_generation": 5,
        "instance_size": "large",
        "vcpu": 2,
        "cores": 1,
        "threads_per_core": 2,
        "smt_enabled": True,
        "memory_gb_emr": 8.0,
        "memory_gb_hardware": 8.0,
        "architecture": "x86_64",
        "processor_manufacturer": "Intel",
        "processor_name": "Intel Xeon — São Paulo geração atual",
        "clock_ghz_sustained": 3.1,
        "family_category": "General purpose",
        "family_id_emr": "STD_CURRENT_GEN",
        "emr_ebs_storage_only": True,
        "emr_is_64_bits_only": True,
        "current_generation": True,
        "bare_metal": False,
        "hypervisor": "nitro",
        "burstable_performance": False,
        "normalization_factor": 4,
        "supports_spot": True,
        "availability_zones": [{"az": "sa-east-1a", "az_id": "sae1-az1"}],
        "storage": {
            "ebs_only": True,
            "local_nvme_ssd": False,
            "total_gb": None,
            "nvme": None,
            "disks": [],
        },
        "ebs": {
            "baseline_mbps": 500,
            "maximum_mbps": 4750,
            "baseline_iops": 2000,
            "maximum_iops": 18750,
            "burstable": True,
            "nvme": "required",
            "optimized_by_default": True,
        },
        "network": {
            "baseline_gbps": 0.75,
            "peak_gbps": 10.0,
            "burstable": True,
            "max_interfaces": 3,
            "ena": "required",
            "efa": False,
        },
        "gpu": None,
    }
    pricing: PricingSpec = {
        "as_of": "2026-10-29T09:00:00+00:00",
        "on_demand_usd_hour": 0.1,
        "emr_fee_usd_hour": 0.024,
        "spot": {"usd_hour": 0.05, "az": "sa-east-1a", "az_id": "sae1-az1"},
        "spot_by_az": [],
        "spot_interruption": {"savings_percent": 50, "interruption_rate": 2},
    }
    return {
        "region": "sa-east-1",
        "release_label": "emr-7.14.0",
        "schema_version": 4,
        "generated_at": "2026-10-29T09:05:00+00:00",
        "az_map": {"sa-east-1a": "sae1-az1"},
        "ebs_gp3_usd_per_gb_month": 0.152,
        "instance_count": 1,
        "instances": [
            {
                "instance_type": "m5.large",
                "static": static,
                "pricing": pricing,
                "emr_yarn": {
                    "nodemanager_memory_mb": 6144,
                    "scheduler_max_allocation_mb": 6144,
                    "scheduler_min_allocation_mb": 1,
                },
                "derived": build_derived(static, pricing, None),
            }
        ],
    }


def test_write_output_atomico_utf8_sem_escape_e_sem_tmp_residual(
    tmp_path: Path,
) -> None:
    path = tmp_path / "out.json"
    payload = _payload()

    write_output(payload, path)

    content = path.read_text(encoding="utf-8")
    assert "São Paulo geração atual" in content  # UTF-8 real, sem \u00e3
    assert content.endswith("\n")
    assert read_payload(path) == payload
    assert [p.name for p in tmp_path.iterdir()] == ["out.json"]


def test_write_output_e_summary_criam_diretorios_pai_automaticamente(
    tmp_path: Path,
) -> None:
    nested_json = tmp_path / "out" / "sa-east-1" / "instances.json"
    nested_md = tmp_path / "reports" / "daily" / "summary.md"

    write_output(_payload(), nested_json)
    write_summary_markdown("## Parte 1", nested_md)
    write_summary_markdown("## Parte 2\n", nested_md)

    assert read_payload(nested_json) == _payload()
    assert nested_md.read_text(encoding="utf-8") == "## Parte 1\n## Parte 2\n"


def test_write_output_read_payload_e_summary_io_error(tmp_path: Path) -> None:
    blocker = tmp_path / "arquivo-regular"
    blocker.write_text("bloqueio", encoding="utf-8")
    blocked_file = blocker / "out.json"

    with pytest.raises(StorageError):
        write_output(_payload(), blocked_file)

    with pytest.raises(StorageError):
        read_payload(tmp_path / "nao-existe.json")

    with pytest.raises(StorageError):
        write_summary_markdown("## resumo", blocked_file)
