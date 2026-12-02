"""Testes para emr_instances.reporting (diff semântico, movers e resumo Markdown)."""

from __future__ import annotations

import copy
import json

from emr_instances.derived import build_derived
from emr_instances.models import Payload, PricingSpec, StaticSpec
from emr_instances.reporting import (
    diff_payloads,
    payloads_semantically_equal,
    render_summary_markdown,
)
from emr_instances.validation import evaluate_coverage


def _payload(
    *,
    generated_at: str = "2026-10-29T09:05:00+00:00",
    as_of: str = "2026-10-29T09:00:00+00:00",
    spot_usd: float = 0.05,
    on_demand_usd: float = 0.1,
    emr_fee_usd: float = 0.024,
    interruption_rate: int = 2,
    ebs_gp3: float = 0.152,
    release_label: str = "emr-7.14.0",
) -> Payload:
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
        "processor_name": "Intel Xeon",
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
        "as_of": as_of,
        "on_demand_usd_hour": on_demand_usd,
        "emr_fee_usd_hour": emr_fee_usd,
        "spot": {"usd_hour": spot_usd, "az": "sa-east-1a", "az_id": "sae1-az1"},
        "spot_by_az": [],
        "spot_interruption": {
            "savings_percent": 50,
            "interruption_rate": interruption_rate,
        },
    }
    return {
        "region": "sa-east-1",
        "release_label": release_label,
        "schema_version": 4,
        "generated_at": generated_at,
        "az_map": {"sa-east-1a": "sae1-az1"},
        "ebs_gp3_usd_per_gb_month": ebs_gp3,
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


def test_payloads_semantically_equal_ignora_apenas_timestamps() -> None:
    day1 = _payload(
        generated_at="2026-10-29T09:05:00+00:00",
        as_of="2026-10-29T09:00:00+00:00",
    )
    day2_same = _payload(
        generated_at="2026-10-30T09:05:00+00:00",
        as_of="2026-10-30T09:00:00+00:00",
    )
    day2_price_changed = _payload(
        generated_at="2026-10-30T09:05:00+00:00",
        as_of="2026-10-30T09:00:00+00:00",
        spot_usd=0.06,
    )

    assert payloads_semantically_equal(day1, day2_same) is True
    assert payloads_semantically_equal(day1, day2_price_changed) is False


def test_diff_payloads_primeiro_snapshot_e_remocoes() -> None:
    curr = _payload()
    first = diff_payloads(None, curr)
    assert first.previous_release is None
    assert first.added_instances == ("m5.large",)
    assert first.removed_instances == ()
    assert first.semantically_changed is True

    prev = _payload(release_label="emr-7.13.0", spot_usd=0.05)
    removed_item = copy.deepcopy(prev["instances"][0])
    removed_item["instance_type"] = "c4.large"
    prev["instances"].append(removed_item)

    curr2 = _payload(
        release_label="emr-7.14.0",
        spot_usd=0.07,
        on_demand_usd=0.11,
        emr_fee_usd=0.028,
        interruption_rate=3,
        ebs_gp3=0.16,
    )
    added_item = copy.deepcopy(curr2["instances"][0])
    added_item["instance_type"] = "r8gd.4xlarge"
    curr2["instances"].append(added_item)
    curr2["instance_count"] = 2

    diff = diff_payloads(prev, curr2)
    assert diff.semantically_changed is True
    assert diff.previous_release == "emr-7.13.0"
    assert diff.current_release == "emr-7.14.0"
    assert diff.added_instances == ("r8gd.4xlarge",)
    assert diff.removed_instances == ("c4.large",)
    assert diff.ebs_gp3_change == (0.152, 0.16)
    assert len(diff.top_spot_movers) == 1
    assert diff.top_spot_movers[0].instance_type == "m5.large"
    assert diff.top_spot_movers[0].delta_percent > 0
    assert len(diff.on_demand_changes) == 1
    assert diff.on_demand_changes[0].delta_percent == 10.0
    assert len(diff.emr_fee_changes) == 1
    assert len(diff.interruption_changes) == 1
    assert diff.interruption_changes[0].previous_rate == 2
    assert diff.interruption_changes[0].current_rate == 3

    report = evaluate_coverage(curr2["instances"])
    md = render_summary_markdown(
        curr2,
        report,
        diff=diff,
        durations_seconds={"pricing_on_demand": 12.34, "ec2_hardware": 3.21},
        written=True,
    )
    assert "emr-7.13.0" in md
    assert "emr-7.14.0" in md
    assert "r8gd.4xlarge" in md
    assert "c4.large" in md
    assert "EBS gp3 (USD/GB-mês)" in md
    assert "Preço On-Demand (EC2)" in md
    assert "Taxa horária do EMR" in md
    assert "Faixa de interrupção Spot" in md
    assert "pricing_on_demand" in md
    assert json.loads(json.dumps(curr2)) == curr2
