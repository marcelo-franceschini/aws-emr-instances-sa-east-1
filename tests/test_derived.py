"""Testes unitários puros para emr_instances.derived (desacoplados do collector)."""

from __future__ import annotations

from emr_instances.derived import build_derived
from emr_instances.models import PricingSpec, SpotAzStats, StaticSpec, YarnDefaults


def _static(
    *,
    vcpu: int | None = 16,
    cores: int | None = 16,
    threads_per_core: int | None = 1,
    ebs_only: bool = False,
) -> StaticSpec:
    return {
        "instance_family": "r8gd",
        "family_generation": 8,
        "instance_size": "4xlarge",
        "vcpu": vcpu,
        "cores": cores,
        "threads_per_core": threads_per_core,
        "smt_enabled": threads_per_core > 1 if threads_per_core is not None else None,
        "memory_gb_emr": 122.0,
        "memory_gb_hardware": 128.0,
        "architecture": "arm64",
        "processor_manufacturer": "AWS",
        "processor_name": "AWS Graviton4 Processor",
        "clock_ghz_sustained": 2.8,
        "family_category": "Memory optimized",
        "family_id_emr": "HI_MEM_CURRENT_GEN",
        "emr_ebs_storage_only": ebs_only,
        "emr_is_64_bits_only": True,
        "current_generation": True,
        "bare_metal": False,
        "hypervisor": "nitro",
        "burstable_performance": False,
        "normalization_factor": 32,
        "supports_spot": True,
        "availability_zones": [{"az": "sa-east-1c", "az_id": "sae1-az2"}],
        "storage": {
            "ebs_only": ebs_only,
            "local_nvme_ssd": not ebs_only,
            "total_gb": None if ebs_only else 950,
            "nvme": None if ebs_only else "required",
            "disks": [] if ebs_only else [{"count": 1, "size_gb": 950, "type": "ssd"}],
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
            "baseline_gbps": 8.0,
            "peak_gbps": 15.0,
            "burstable": True,
            "max_interfaces": 8,
            "ena": "required",
            "efa": False,
        },
        "gpu": None,
    }


def _stats(
    az: str = "sa-east-1c",
    az_id: str | None = "sae1-az2",
    *,
    current: float = 1.1793,
    mean_7d: float = 1.26,
) -> SpotAzStats:
    return {
        "az": az,
        "az_id": az_id,
        "current_usd_hour": current,
        "window_days": 30,
        "observed_days": 30.0,
        "min_usd_hour": 1.1,
        "mean_usd_hour": 1.2,
        "median_usd_hour": 1.19,
        "p95_usd_hour": 1.3,
        "max_usd_hour": 1.4,
        "stddev_usd_hour": 0.06,
        "mean_7d_usd_hour": mean_7d,
        "p95_7d_usd_hour": 1.32,
        "price_changes": 12,
    }


def _pricing(
    *,
    fee: float | None = 0.4,
    has_spot: bool = True,
    stats_az: str = "sa-east-1c",
    stats_az_id: str | None = "sae1-az2",
    extra_az: SpotAzStats | None = None,
) -> PricingSpec:
    by_az: list[SpotAzStats] = []
    if has_spot:
        by_az.append(_stats(stats_az, stats_az_id))
        if extra_az is not None:
            by_az.append(extra_az)
    return {
        "as_of": "2026-10-29T09:00:00+00:00",
        "on_demand_usd_hour": 1.8616,
        "emr_fee_usd_hour": fee,
        "spot": (
            {"usd_hour": 1.1793, "az": "sa-east-1c", "az_id": "sae1-az2"}
            if has_spot
            else None
        ),
        "spot_by_az": by_az,
        "spot_interruption": {"savings_percent": 46, "interruption_rate": 4},
    }


def _yarn(memory_mb: int = 114688) -> YarnDefaults:
    return {
        "nodemanager_memory_mb": memory_mb,
        "scheduler_max_allocation_mb": memory_mb,
        "scheduler_min_allocation_mb": 1,
    }


def test_build_derived_completo_graviton_e_metricas_p95_e_core() -> None:
    derived = build_derived(_static(), _pricing(), _yarn())

    assert derived == {
        "memory_gb_per_vcpu": 8.0,
        "memory_gb_emr_per_vcpu": 7.625,
        "yarn_memory_gb": 112.0,
        "yarn_memory_gb_per_vcpu": 7.0,
        "yarn_memory_gb_per_core": 7.0,
        "yarn_memory_share_of_hardware": 0.875,
        "os_emr_memory_overhead_gb": 16.0,
        "local_disk_gb_per_vcpu": 59.375,
        "local_disk_gb_per_yarn_gb": round(950 / 112.0, 3),
        "ebs_baseline_mbps_per_vcpu": 312.5,
        "network_baseline_gbps_per_vcpu": 0.5,
        "total_on_demand_usd_hour": 2.2616,
        "total_spot_usd_hour": 1.5793,
        "total_spot_p95_usd_hour": 1.7,
        "spot_discount_percent": 36.7,
        "spot_volatility_cv": 0.05,
        "spot_trend_7d_vs_30d_ratio": 1.05,
        "spot_az_spread_percent": None,
        "total_spot_usd_per_vcpu_hour": 0.098706,
        "total_spot_usd_per_core_hour": 0.098706,
        "total_spot_usd_per_memory_gb_hour": 0.012338,
        "total_spot_usd_per_yarn_gb_hour": 0.014101,
        "total_spot_usd_per_normalization_unit_hour": 0.049353,
        "total_spot_p95_usd_per_vcpu_hour": 0.10625,
        "total_spot_p95_usd_per_core_hour": 0.10625,
        "total_spot_p95_usd_per_memory_gb_hour": 0.013281,
        "total_spot_p95_usd_per_yarn_gb_hour": 0.015179,
        "total_spot_p95_usd_per_normalization_unit_hour": 0.053125,
        "total_on_demand_usd_per_vcpu_hour": 0.14135,
        "total_on_demand_usd_per_core_hour": 0.14135,
        "total_on_demand_usd_per_memory_gb_hour": 0.017669,
        "total_on_demand_usd_per_yarn_gb_hour": 0.020193,
        "total_on_demand_usd_per_normalization_unit_hour": 0.070675,
    }


def test_build_derived_spot_az_spread_percent_multi_az() -> None:
    """Com >= 2 AZs, calcula dispersão percentual entre AZ mais cara e mais barata."""
    expensive = _stats("sa-east-1a", "sae1-az3", current=1.474125)
    derived = build_derived(_static(), _pricing(extra_az=expensive), _yarn())
    # (1.474125 - 1.1793) / 1.1793 = 25.0%
    assert derived["spot_az_spread_percent"] == 25.0


def test_build_derived_x86_com_smt_dobra_custo_por_core_fisico() -> None:
    """Em x86 com 16 vCPUs e 8 cores físicos (SMT=2), custo/core = 2x custo/vCPU."""
    derived = build_derived(
        _static(vcpu=16, cores=8, threads_per_core=2),
        _pricing(),
        _yarn(),
    )
    assert derived["yarn_memory_gb_per_vcpu"] == 7.0
    assert derived["yarn_memory_gb_per_core"] == 14.0
    assert derived["total_spot_usd_per_core_hour"] == round(1.5793 / 8, 6)
    assert derived["total_spot_p95_usd_per_core_hour"] == round(1.7 / 8, 6)
    assert derived["total_on_demand_usd_per_core_hour"] == round(2.2616 / 8, 6)


def test_build_derived_evita_duplo_arredondamento() -> None:
    """Usa `nodemanager_memory_mb / 1024` bruto nos cálculos derivados."""
    derived = build_derived(_static(vcpu=4, cores=4), _pricing(), _yarn(17572))
    raw_yarn_gb = 17572 / 1024.0
    assert derived["yarn_memory_gb"] == round(raw_yarn_gb, 3)
    assert derived["total_spot_usd_per_yarn_gb_hour"] == round(1.5793 / raw_yarn_gb, 6)
    assert derived["local_disk_gb_per_yarn_gb"] == round(950 / raw_yarn_gb, 3)


def test_build_derived_sem_taxa_do_emr_ou_yarn_ou_spot() -> None:
    no_fee = build_derived(_static(), _pricing(fee=None), _yarn())
    assert no_fee["total_on_demand_usd_hour"] is None
    assert no_fee["total_spot_usd_hour"] is None
    assert no_fee["total_spot_p95_usd_hour"] is None
    assert no_fee["total_spot_p95_usd_per_core_hour"] is None
    assert no_fee["spot_discount_percent"] == 36.7

    no_yarn = build_derived(_static(), _pricing(), None)
    assert no_yarn["yarn_memory_gb"] is None
    assert no_yarn["yarn_memory_gb_per_core"] is None
    assert no_yarn["local_disk_gb_per_yarn_gb"] is None
    assert no_yarn["os_emr_memory_overhead_gb"] is None
    assert no_yarn["total_spot_p95_usd_per_yarn_gb_hour"] is None
    assert no_yarn["total_spot_p95_usd_per_memory_gb_hour"] == 0.013281
    assert no_yarn["total_on_demand_usd_per_memory_gb_hour"] == 0.017669
    assert no_yarn["total_spot_usd_hour"] == 1.5793

    no_spot = build_derived(_static(), _pricing(has_spot=False), _yarn())
    assert no_spot["total_spot_usd_hour"] is None
    assert no_spot["spot_volatility_cv"] is None
    assert no_spot["spot_trend_7d_vs_30d_ratio"] is None
    assert no_spot["spot_az_spread_percent"] is None
    assert no_spot["total_on_demand_usd_hour"] == 2.2616


def test_build_derived_faz_match_de_az_stats_por_az_id_canonico() -> None:
    """Mesmo se o nome da AZ diferir, o match por `az_id` acha a estatística."""
    derived = build_derived(
        _static(),
        _pricing(stats_az="sa-east-1a", stats_az_id="sae1-az2"),
        _yarn(),
    )
    assert derived["total_spot_p95_usd_hour"] == 1.7
    assert derived["spot_volatility_cv"] == 0.05
    assert derived["spot_trend_7d_vs_30d_ratio"] == 1.05


def test_build_derived_ebs_only_e_denominador_zero() -> None:
    ebs_only = build_derived(_static(ebs_only=True), _pricing(), _yarn())
    assert ebs_only["local_disk_gb_per_vcpu"] == 0.0
    assert ebs_only["local_disk_gb_per_yarn_gb"] == 0.0

    for zero_or_none in (None, 0):
        d = build_derived(
            _static(vcpu=zero_or_none, cores=zero_or_none), _pricing(), _yarn()
        )
        assert d["memory_gb_per_vcpu"] is None
        assert d["total_spot_usd_per_vcpu_hour"] is None
        assert d["total_spot_usd_per_core_hour"] is None
        assert d["total_spot_usd_hour"] == 1.5793
