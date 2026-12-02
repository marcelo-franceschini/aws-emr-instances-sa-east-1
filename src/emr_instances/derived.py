"""Campos calculados a partir dos outros blocos do registro.

Existem para que quem consome o JSON (jq, pandas, um LLM compondo jq) filtre e
ordene sem refazer aritmética. Tudo é razão, soma ou diferença de dados já
presentes em `static`, `pricing` e `emr_yarn`; nenhuma fonte externa entra aqui.

As grandezas intermediárias (memória YARN em GiB, custos totais) são mantidas
sem arredondamento durante os cálculos derivados e arredondadas apenas na saída,
evitando erro cumulativo de duplo arredondamento.
"""

from __future__ import annotations

from emr_instances.models import (
    DerivedSpec,
    PricingSpec,
    SpotAzStats,
    StaticSpec,
    YarnDefaults,
)

__all__ = ["build_derived"]

_MIB_PER_GIB = 1024.0


def build_derived(
    static: StaticSpec,
    pricing: PricingSpec,
    yarn: YarnDefaults | None,
) -> DerivedSpec:
    """Calcula o bloco `derived` de uma instância.

    Qualquer entrada ausente deixa None só os campos que dependem dela.
    """
    vcpu = static["vcpu"]
    cores = static["cores"]
    hw_mem = static["memory_gb_hardware"]
    norm = static["normalization_factor"]

    raw_yarn_gb = yarn["nodemanager_memory_mb"] / _MIB_PER_GIB if yarn else None

    emr_fee = pricing["emr_fee_usd_hour"]
    on_demand = pricing["on_demand_usd_hour"]
    spot = pricing["spot"]
    az_stats = _stats_for_cheapest_az(pricing)

    raw_total_on_demand = _raw_add(on_demand, emr_fee)
    raw_total_spot = _raw_add(spot["usd_hour"] if spot else None, emr_fee)
    raw_total_spot_p95 = _raw_add(
        az_stats["p95_usd_hour"] if az_stats else None, emr_fee
    )

    return {
        "memory_gb_per_vcpu": _div(hw_mem, vcpu, 3),
        "memory_gb_emr_per_vcpu": _div(static["memory_gb_emr"], vcpu, 3),
        "yarn_memory_gb": round(raw_yarn_gb, 3) if raw_yarn_gb is not None else None,
        "yarn_memory_gb_per_vcpu": _div(raw_yarn_gb, vcpu, 3),
        "yarn_memory_gb_per_core": _div(raw_yarn_gb, cores, 3),
        "yarn_memory_share_of_hardware": _div(raw_yarn_gb, hw_mem, 3),
        "os_emr_memory_overhead_gb": _sub(hw_mem, raw_yarn_gb, 3),
        "local_disk_gb_per_vcpu": _local_disk_per_vcpu(static),
        "local_disk_gb_per_yarn_gb": _local_disk_per_yarn_gb(static, raw_yarn_gb),
        "ebs_baseline_mbps_per_vcpu": _div(static["ebs"]["baseline_mbps"], vcpu, 3),
        "network_baseline_gbps_per_vcpu": _div(
            static["network"]["baseline_gbps"], vcpu, 3
        ),
        "total_on_demand_usd_hour": _round_opt(raw_total_on_demand, 6),
        "total_spot_usd_hour": _round_opt(raw_total_spot, 6),
        "total_spot_p95_usd_hour": _round_opt(raw_total_spot_p95, 6),
        "spot_discount_percent": (
            _spot_discount(on_demand, spot["usd_hour"]) if spot else None
        ),
        "spot_volatility_cv": _volatility(az_stats),
        "spot_trend_7d_vs_30d_ratio": _spot_trend(az_stats),
        "spot_az_spread_percent": _spot_az_spread(pricing),
        "total_spot_usd_per_vcpu_hour": _div(raw_total_spot, vcpu, 6),
        "total_spot_usd_per_core_hour": _div(raw_total_spot, cores, 6),
        "total_spot_usd_per_memory_gb_hour": _div(raw_total_spot, hw_mem, 6),
        "total_spot_usd_per_yarn_gb_hour": _div(raw_total_spot, raw_yarn_gb, 6),
        "total_spot_usd_per_normalization_unit_hour": _div(raw_total_spot, norm, 6),
        "total_spot_p95_usd_per_vcpu_hour": _div(raw_total_spot_p95, vcpu, 6),
        "total_spot_p95_usd_per_core_hour": _div(raw_total_spot_p95, cores, 6),
        "total_spot_p95_usd_per_memory_gb_hour": _div(raw_total_spot_p95, hw_mem, 6),
        "total_spot_p95_usd_per_yarn_gb_hour": _div(raw_total_spot_p95, raw_yarn_gb, 6),
        "total_spot_p95_usd_per_normalization_unit_hour": _div(
            raw_total_spot_p95, norm, 6
        ),
        "total_on_demand_usd_per_vcpu_hour": _div(raw_total_on_demand, vcpu, 6),
        "total_on_demand_usd_per_core_hour": _div(raw_total_on_demand, cores, 6),
        "total_on_demand_usd_per_memory_gb_hour": _div(raw_total_on_demand, hw_mem, 6),
        "total_on_demand_usd_per_yarn_gb_hour": _div(
            raw_total_on_demand, raw_yarn_gb, 6
        ),
        "total_on_demand_usd_per_normalization_unit_hour": _div(
            raw_total_on_demand, norm, 6
        ),
    }


def _div(
    numerator: float | None, denominator: float | None, digits: int
) -> float | None:
    """Razão arredondada; None se faltar um lado ou o denominador for zero."""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return round(numerator / denominator, digits)


def _raw_add(a: float | None, b: float | None) -> float | None:
    """Soma exata de custos; None se faltar uma parcela, para não subestimar."""
    if a is None or b is None:
        return None
    return a + b


def _sub(a: float | None, b: float | None, digits: int) -> float | None:
    """Diferença arredondada entre duas grandezas; None se faltar uma delas."""
    if a is None or b is None:
        return None
    return round(a - b, digits)


def _round_opt(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None


def _local_disk_per_vcpu(static: StaticSpec) -> float | None:
    """GB de disco local por vCPU; instância EBS-only tem zero, não ausência."""
    storage = static["storage"]
    if storage["ebs_only"] is True:
        return 0.0
    return _div(storage["total_gb"], static["vcpu"], 3)


def _local_disk_per_yarn_gb(
    static: StaticSpec, raw_yarn_gb: float | None
) -> float | None:
    """GB de disco local por GB de YARN; 0 em EBS-only quando YARN é conhecido."""
    if raw_yarn_gb is None or raw_yarn_gb == 0:
        return None
    storage = static["storage"]
    if storage["ebs_only"] is True:
        return 0.0
    return _div(storage["total_gb"], raw_yarn_gb, 3)


def _spot_discount(on_demand: float | None, spot: float) -> float | None:
    """Desconto do spot sobre o on-demand, só da parte do EC2, em pontos percentuais."""
    if on_demand is None or on_demand == 0:
        return None
    return round((1.0 - spot / on_demand) * 100.0, 1)


def _stats_for_cheapest_az(pricing: PricingSpec) -> SpotAzStats | None:
    """Estatísticas da AZ onde o spot está mais barato agora.

    Prefere correspondência por `az_id` canônico quando disponível em ambos os
    lados, com fallback para o nome `az`.
    """
    spot = pricing["spot"]
    if spot is None:
        return None
    spot_az_id = spot["az_id"]
    if spot_az_id is not None:
        for stats in pricing["spot_by_az"]:
            if stats["az_id"] == spot_az_id:
                return stats
    for stats in pricing["spot_by_az"]:
        if stats["az"] == spot["az"]:
            return stats
    return None


def _volatility(stats: SpotAzStats | None) -> float | None:
    """Coeficiente de variação (desvio sobre a média) do preço spot na janela."""
    if stats is None:
        return None
    return _div(stats["stddev_usd_hour"], stats["mean_usd_hour"], 3)


def _spot_trend(stats: SpotAzStats | None) -> float | None:
    """Razão entre a média spot dos últimos 7d e a média da janela completa."""
    if stats is None:
        return None
    return _div(stats["mean_7d_usd_hour"], stats["mean_usd_hour"], 3)


def _spot_az_spread(pricing: PricingSpec) -> float | None:
    """Dispersão percentual do spot vigente entre a AZ mais cara e a mais barata."""
    by_az = pricing["spot_by_az"]
    if len(by_az) < 2:
        return None
    currents = [stats["current_usd_hour"] for stats in by_az]
    lowest = min(currents)
    if lowest <= 0:
        return None
    return round(((max(currents) - lowest) / lowest) * 100.0, 1)
