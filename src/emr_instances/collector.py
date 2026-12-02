"""Orquestração paralela da coleta, junção de fontes e montagem do payload."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import requests

from emr_instances.aws import AwsClients
from emr_instances.config import REGION, CollectConfig
from emr_instances.derived import build_derived
from emr_instances.http import build_http_session
from emr_instances.models import (
    SCHEMA_VERSION,
    AvailabilityZoneRef,
    HardwareSpec,
    InstanceRecord,
    Payload,
    PricingProduct,
    PricingSpec,
    SpotAzStats,
    SpotInfo,
    SpotInterruption,
    StaticSpec,
    YarnDefaults,
)
from emr_instances.sources.ec2 import (
    availability_zone_ids,
    availability_zones,
    empty_hardware,
    instance_hardware,
)
from emr_instances.sources.emr import supported_instance_types
from emr_instances.sources.pricing import ebs_gp3_price, emr_fees, on_demand_prices
from emr_instances.sources.spot import (
    ZoneIds,
    az_statistics,
    cheapest_current,
    interruption_frequency,
    spot_price_history,
)
from emr_instances.sources.yarn import yarn_defaults
from emr_instances.validation import (
    CoverageReport,
    evaluate_coverage,
    validate_coverage,
)

if TYPE_CHECKING:
    from mypy_boto3_ec2 import EC2Client
    from mypy_boto3_emr import EMRClient
    from mypy_boto3_emr.type_defs import SupportedInstanceTypeTypeDef
    from mypy_boto3_pricing import PricingClient

__all__ = [
    "CollectedSources",
    "CollectionResult",
    "CoverageReport",
    "build_payload",
    "build_records",
    "collect_catalog",
    "collect_records",
    "collect_sources",
    "evaluate_coverage",
    "validate_coverage",
]

logger = logging.getLogger(__name__)
_FAMILY_GEN_RE = re.compile(r"^[a-z]+(\d+)")


def _parse_family_generation(family: str) -> int | None:
    """Extrai a geração numérica da família (ex.: `r8gd` -> `8`, `m6in` -> `6`)."""
    match = _FAMILY_GEN_RE.match(family)
    return int(match.group(1)) if match else None


@dataclass(frozen=True, slots=True)
class CollectedSources:
    """Agregado imutável com todas as fontes brutas coletadas antes do join."""

    instances: Iterable[SupportedInstanceTypeTypeDef]
    hardware: dict[str, HardwareSpec] = field(default_factory=dict)
    zones: dict[str, list[str]] = field(default_factory=dict)
    products: dict[str, PricingProduct] = field(default_factory=dict)
    fees: dict[str, float] = field(default_factory=dict)
    spot: dict[str, SpotInfo] = field(default_factory=dict)
    spot_stats: dict[str, list[SpotAzStats]] = field(default_factory=dict)
    interruption: dict[str, SpotInterruption] = field(default_factory=dict)
    yarn: dict[str, YarnDefaults] = field(default_factory=dict)
    zone_ids: ZoneIds = field(default_factory=dict)
    ebs_gp3_usd_per_gb_month: float | None = None


@dataclass(frozen=True, slots=True)
class CollectionResult:
    """Resultado completo da coleta (registros + metadados de envelope)."""

    records: list[InstanceRecord]
    az_map: dict[str, str]
    ebs_gp3_usd_per_gb_month: float | None
    as_of: str
    durations_seconds: dict[str, float]


def _timed[T](name: str, fn: Callable[[], T]) -> tuple[T, float]:
    """Executa uma fonte medindo duração em segundos para observabilidade."""
    start = time.perf_counter()
    result = fn()
    elapsed = round(time.perf_counter() - start, 3)
    logger.info("Fonte '%s' concluída em %.2fs", name, elapsed)
    return result, elapsed


def _with_http_session[T](
    fn: Callable[[requests.Session], T],
    session: requests.Session | None,
    *,
    max_retries: int,
) -> T:
    """Cria uma `requests.Session` dedicada por worker quando não há sessão injetada.

    `requests.Session` não é oficialmente thread-safe; isolar a sessão por thread
    elimina condições de corrida entre chamadas concorrentes a hosts distintos.
    """
    if session is not None:
        return fn(session)
    with build_http_session(max_retries=max_retries) as dedicated:
        return fn(dedicated)


def _canonical_az_map(zone_ids: ZoneIds) -> dict[str, str]:
    """Ordena o mapa `{az_name: az_id}` por `az_id` canônico para saída estável."""
    return dict(sorted(zone_ids.items(), key=lambda pair: (pair[1], pair[0])))


def collect_sources(
    emr: EMRClient,
    ec2: EC2Client,
    pricing: PricingClient,
    release_label: str,
    config: CollectConfig | None = None,
    *,
    now: datetime | None = None,
    session: requests.Session | None = None,
) -> tuple[CollectedSources, str, dict[str, float]]:
    """Coleta todas as fontes em paralelo com fail-fast e spot particionado por AZ.

    `ec2:DescribeAvailabilityZones` roda primeiro (~150ms) para descobrir as AZs
    da região e permitir que `DescribeSpotPriceHistory` seja paralelizado por AZ.
    As demais 9 fontes executam concorrentemente no `ThreadPoolExecutor`; se
    qualquer uma falhar, futuros pendentes são cancelados imediatamente.
    """
    cfg = config or CollectConfig()
    ref_now = now or datetime.now(UTC)

    logger.info(
        "Iniciando coleta paralela (%d workers) para EMR %s em %s...",
        cfg.max_workers,
        release_label,
        cfg.region,
    )

    ec2_az_ids, t_az_ids = _timed(
        "ec2_availability_zones", lambda: availability_zone_ids(ec2)
    )
    spot_zones = sorted(ec2_az_ids) or None

    executor = ThreadPoolExecutor(max_workers=cfg.max_workers)
    try:
        f_emr = executor.submit(
            _timed,
            "emr_supported_types",
            lambda: supported_instance_types(emr, release_label),
        )
        f_hw = executor.submit(_timed, "ec2_hardware", lambda: instance_hardware(ec2))
        f_zones = executor.submit(
            _timed, "ec2_offerings", lambda: availability_zones(ec2)
        )
        f_od = executor.submit(
            _timed,
            "pricing_on_demand",
            lambda: on_demand_prices(pricing, region=cfg.region),
        )
        f_fees = executor.submit(
            _timed,
            "pricing_emr_fees",
            lambda: emr_fees(pricing, region=cfg.region),
        )
        f_gp3 = executor.submit(
            _timed,
            "pricing_ebs_gp3",
            lambda: ebs_gp3_price(pricing, region=cfg.region),
        )
        f_spot = executor.submit(
            _timed,
            "ec2_spot_history",
            lambda: spot_price_history(
                ec2,
                now=ref_now,
                days=cfg.spot_history_days,
                availability_zones=spot_zones,
            ),
        )
        f_yarn = executor.submit(
            _timed,
            "emr_yarn_docs",
            lambda: _with_http_session(
                lambda http: yarn_defaults(
                    session=http, timeout=cfg.http_timeout_seconds
                ),
                session,
                max_retries=cfg.http_max_retries,
            ),
        )
        f_advisor = executor.submit(
            _timed,
            "spot_advisor",
            lambda: _with_http_session(
                lambda http: interruption_frequency(
                    cfg.region, session=http, timeout=cfg.http_timeout_seconds
                ),
                session,
                max_retries=cfg.http_max_retries,
            ),
        )

        all_futures: tuple[Future[tuple[Any, float]], ...] = (
            f_emr,
            f_hw,
            f_zones,
            f_od,
            f_fees,
            f_gp3,
            f_spot,
            f_yarn,
            f_advisor,
        )
        for completed in as_completed(all_futures):
            completed.result()

        instances, t_emr = f_emr.result()
        hardware, t_hw = f_hw.result()
        zones, t_zones = f_zones.result()
        products, t_od = f_od.result()
        fees, t_fees = f_fees.result()
        gp3_price, t_gp3 = f_gp3.result()
        (series, spot_zone_ids), t_spot = f_spot.result()
        yarn, t_yarn = f_yarn.result()
        interruption, t_advisor = f_advisor.result()
    except BaseException:
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)

    # DescribeAvailabilityZones é a fonte autoritativa; o histórico spot entra
    # como fallback/complemento quando a permissão opcional não foi concedida.
    merged_zone_ids: ZoneIds = {**spot_zone_ids, **ec2_az_ids}

    spot_stats = az_statistics(
        series,
        now=ref_now,
        days=cfg.spot_history_days,
        zone_ids=merged_zone_ids,
    )
    spot = cheapest_current(spot_stats)

    logger.info(
        "Coleta concluída: %d EMR, %d EC2, %d on-demand, %d taxas EMR, %d spot, "
        "%d YARN, %d Spot Advisor, %d AZs mapeadas",
        len(instances),
        len(hardware),
        len(products),
        len(fees),
        len(spot),
        len(yarn),
        len(interruption),
        len(merged_zone_ids),
    )

    durations = {
        "emr_supported_types": t_emr,
        "ec2_hardware": t_hw,
        "ec2_offerings": t_zones,
        "ec2_availability_zones": t_az_ids,
        "pricing_on_demand": t_od,
        "pricing_emr_fees": t_fees,
        "pricing_ebs_gp3": t_gp3,
        "ec2_spot_history": t_spot,
        "emr_yarn_docs": t_yarn,
        "spot_advisor": t_advisor,
    }
    sources = CollectedSources(
        instances=instances,
        hardware=hardware,
        zones=zones,
        products=products,
        fees=fees,
        spot=spot,
        spot_stats=spot_stats,
        interruption=interruption,
        yarn=yarn,
        zone_ids=merged_zone_ids,
        ebs_gp3_usd_per_gb_month=gp3_price,
    )
    return sources, ref_now.isoformat(), durations


def build_records(sources: CollectedSources, as_of: str) -> list[InstanceRecord]:
    """Combina as fontes num registro por instância, ordenado por `instance_type`.

    O universo é sempre o que o EMR devolve: as outras fontes entram por join.
    """
    records: list[InstanceRecord] = []
    for instance in sorted(sources.instances, key=lambda i: i["Type"]):
        instance_type = instance["Type"]
        product = sources.products.get(instance_type)
        static = _build_static(
            instance,
            sources.hardware.get(instance_type) or empty_hardware(),
            sources.zones.get(instance_type, []),
            product,
            sources.zone_ids,
        )
        pricing_block: PricingSpec = {
            "as_of": as_of,
            "on_demand_usd_hour": product["usd_hour"] if product else None,
            "emr_fee_usd_hour": sources.fees.get(instance_type),
            "spot": sources.spot.get(instance_type),
            "spot_by_az": sources.spot_stats.get(instance_type, []),
            "spot_interruption": sources.interruption.get(instance_type),
        }
        yarn_block = sources.yarn.get(instance_type)
        records.append(
            {
                "instance_type": instance_type,
                "static": static,
                "pricing": pricing_block,
                "emr_yarn": yarn_block,
                "derived": build_derived(static, pricing_block, yarn_block),
            }
        )
    return records


def _build_static(
    instance: SupportedInstanceTypeTypeDef,
    hardware: HardwareSpec,
    zones: list[str],
    product: PricingProduct | None,
    zone_ids: ZoneIds,
) -> StaticSpec:
    """Monta o bloco `static` juntando EMR, EC2, ofertas por AZ e Price List."""
    instance_type = instance["Type"]
    memory_emr = instance.get("MemoryGB")
    paired_zones: list[AvailabilityZoneRef] = sorted(
        ({"az": az, "az_id": zone_ids.get(az)} for az in zones),
        key=lambda ref: (ref["az_id"] or "", ref["az"]),
    )
    instance_family, _, raw_size = instance_type.partition(".")
    return {
        "instance_family": instance_family,
        "family_generation": _parse_family_generation(instance_family),
        "instance_size": raw_size or None,
        "vcpu": hardware["vcpu"],
        "cores": hardware["cores"],
        "threads_per_core": hardware["threads_per_core"],
        "smt_enabled": hardware["smt_enabled"],
        "memory_gb_emr": round(memory_emr, 2) if memory_emr is not None else None,
        "memory_gb_hardware": hardware["memory_gb_hardware"],
        "architecture": hardware["architecture"],
        "processor_manufacturer": hardware["processor_manufacturer"],
        "processor_name": product["processor_name"] if product else None,
        "clock_ghz_sustained": hardware["clock_ghz_sustained"],
        "family_category": product["family_category"] if product else None,
        "family_id_emr": instance.get("InstanceFamilyId"),
        "emr_ebs_storage_only": instance.get("EbsStorageOnly"),
        "emr_is_64_bits_only": instance.get("Is64BitsOnly"),
        "current_generation": hardware["current_generation"],
        "bare_metal": hardware["bare_metal"],
        "hypervisor": hardware["hypervisor"],
        "burstable_performance": hardware["burstable_performance"],
        "normalization_factor": product["normalization_factor"] if product else None,
        "supports_spot": hardware["supports_spot"],
        "availability_zones": paired_zones,
        "storage": hardware["storage"],
        "ebs": {
            "baseline_mbps": hardware["ebs"]["baseline_mbps"],
            "maximum_mbps": hardware["ebs"]["maximum_mbps"],
            "baseline_iops": hardware["ebs"]["baseline_iops"],
            "maximum_iops": hardware["ebs"]["maximum_iops"],
            "burstable": hardware["ebs"]["burstable"],
            "nvme": hardware["ebs"]["nvme"],
            "optimized_by_default": instance.get("EbsOptimizedByDefault"),
        },
        "network": hardware["network"],
        "gpu": hardware["gpu"],
    }


def collect_catalog(
    clients: AwsClients,
    release_label: str,
    config: CollectConfig | None = None,
    *,
    now: datetime | None = None,
    session: requests.Session | None = None,
) -> CollectionResult:
    """Executa a coleta paralela e retorna registros + metadados de envelope."""
    sources, as_of, durations = collect_sources(
        clients.emr,
        clients.ec2,
        clients.pricing,
        release_label,
        config=config,
        now=now,
        session=session,
    )
    records = build_records(sources, as_of)
    return CollectionResult(
        records=records,
        az_map=_canonical_az_map(sources.zone_ids),
        ebs_gp3_usd_per_gb_month=sources.ebs_gp3_usd_per_gb_month,
        as_of=as_of,
        durations_seconds=durations,
    )


def collect_records(
    emr: EMRClient,
    ec2: EC2Client,
    pricing: PricingClient,
    release_label: str,
    config: CollectConfig | None = None,
) -> list[InstanceRecord]:
    """Atalho de alto nível que devolve apenas a lista de `InstanceRecord`."""
    result = collect_catalog(
        AwsClients(emr=emr, ec2=ec2, pricing=pricing),
        release_label,
        config=config,
    )
    return result.records


def build_payload(
    release_label: str,
    records: list[InstanceRecord],
    *,
    region: str = REGION,
    az_map: dict[str, str] | None = None,
    ebs_gp3_usd_per_gb_month: float | None = None,
) -> Payload:
    """Monta o envelope final com metadados e a lista de registros."""
    return {
        "region": region,
        "release_label": release_label,
        "schema_version": SCHEMA_VERSION,
        "generated_at": _utc_now(),
        "az_map": dict(az_map) if az_map is not None else {},
        "ebs_gp3_usd_per_gb_month": ebs_gp3_usd_per_gb_month,
        "instance_count": len(records),
        "instances": records,
    }


def _utc_now() -> str:
    """Instante atual em UTC, no formato ISO 8601."""
    return datetime.now(UTC).isoformat()
