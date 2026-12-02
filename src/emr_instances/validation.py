"""Validação de cobertura e diagnóstico completo da coleta."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

from emr_instances.config import CollectConfig
from emr_instances.errors import CoverageError
from emr_instances.models import InstanceRecord

__all__ = [
    "CheckResult",
    "CoverageReport",
    "evaluate_coverage",
    "validate_coverage",
]

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _Check:
    """Uma checagem de cobertura sobre um campo do registro."""

    label: str
    applies: Callable[[InstanceRecord], bool]
    is_missing: Callable[[InstanceRecord], bool]
    limit_selector: Callable[[CollectConfig], float | None]


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Resultado individual de uma checagem de cobertura."""

    label: str
    missing: int
    applicable: int
    ratio: float
    limit: float | None
    passed: bool


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """Relatório estruturado de qualidade e cobertura da coleta."""

    total_records: int
    checks: tuple[CheckResult, ...]
    counts: tuple[tuple[str, int], ...]
    violations: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.violations


def _always(_record: InstanceRecord) -> bool:
    return True


def _has_local_disk(record: InstanceRecord) -> bool:
    return record["static"]["storage"]["ebs_only"] is False


def _supports_spot(record: InstanceRecord) -> bool:
    return record["static"]["supports_spot"] is not False


def _missing_az_id(record: InstanceRecord) -> bool:
    """Falta o ID canônico de alguma AZ ofertada ou da AZ do spot."""
    static = record["static"]
    spot = record["pricing"]["spot"]
    some_zone = any(z["az_id"] is None for z in static["availability_zones"])
    return some_zone or (spot is not None and spot["az_id"] is None)


def _no_limit(_config: CollectConfig) -> float | None:
    return None


_COVERAGE_CHECKS: tuple[_Check, ...] = (
    _Check(
        "preço on-demand",
        _always,
        lambda r: r["pricing"]["on_demand_usd_hour"] is None,
        lambda c: c.max_missing_price_ratio,
    ),
    _Check(
        "preço spot",
        _supports_spot,
        lambda r: r["pricing"]["spot"] is None,
        lambda c: c.max_missing_price_ratio,
    ),
    _Check(
        "hardware do EC2",
        _always,
        lambda r: r["static"]["vcpu"] is None,
        lambda c: c.max_missing_catalog_ratio,
    ),
    _Check(
        "oferta por AZ",
        _always,
        lambda r: not r["static"]["availability_zones"],
        lambda c: c.max_missing_catalog_ratio,
    ),
    _Check(
        "ID de AZ",
        _always,
        _missing_az_id,
        lambda c: c.max_missing_catalog_ratio,
    ),
    _Check(
        "detalhe de disco local",
        _has_local_disk,
        lambda r: not r["static"]["storage"]["disks"],
        lambda c: c.max_missing_catalog_ratio,
    ),
    _Check(
        "taxa do EMR",
        _always,
        lambda r: r["pricing"]["emr_fee_usd_hour"] is None,
        lambda c: c.max_missing_price_ratio,
    ),
    _Check(
        "padrões de YARN",
        _always,
        lambda r: r["emr_yarn"] is None,
        lambda c: c.max_missing_public_data_ratio,
    ),
    _Check(
        "taxa de interrupção",
        _always,
        lambda r: r["pricing"]["spot_interruption"] is None,
        lambda c: c.max_missing_public_data_ratio,
    ),
    # Campos diagnósticos: ausência parcial é normal na própria AWS.
    _Check(
        "clock sustentado",
        _always,
        lambda r: r["static"]["clock_ghz_sustained"] is None,
        _no_limit,
    ),
    _Check(
        "banda de EBS",
        _always,
        lambda r: r["static"]["ebs"]["baseline_mbps"] is None,
        _no_limit,
    ),
    _Check(
        "banda de rede",
        _always,
        lambda r: r["static"]["network"]["baseline_gbps"] is None,
        _no_limit,
    ),
    _Check(
        "nome do processador",
        _always,
        lambda r: r["static"]["processor_name"] is None,
        _no_limit,
    ),
    _Check(
        "fator de normalização",
        _always,
        lambda r: r["static"]["normalization_factor"] is None,
        _no_limit,
    ),
)

_COVERAGE_COUNTS: tuple[tuple[str, Callable[[InstanceRecord], bool]], ...] = (
    ("com GPU", lambda r: r["static"]["gpu"] is not None),
    ("com disco local", _has_local_disk),
    ("com NVMe local SSD", lambda r: r["static"]["storage"]["local_nvme_ssd"] is True),
    ("com burst de EBS", lambda r: r["static"]["ebs"]["burstable"] is True),
    ("com burst de rede", lambda r: r["static"]["network"]["burstable"] is True),
    ("ARM64 (Graviton)", lambda r: r["static"]["architecture"] == "arm64"),
)


def evaluate_coverage(
    records: list[InstanceRecord],
    config: CollectConfig | None = None,
) -> CoverageReport:
    """Avalia todas as regras de cobertura sem interromper na primeira falha."""
    cfg = config or CollectConfig()
    violations: list[str] = []
    if len(records) < cfg.min_instance_count:
        violations.append(
            f"Total de registros ({len(records)}) abaixo do mínimo exigido "
            f"({cfg.min_instance_count})"
        )

    results: list[CheckResult] = []
    for check in _COVERAGE_CHECKS:
        applicable = [r for r in records if check.applies(r)]
        if not applicable:
            continue
        missing = sum(1 for r in applicable if check.is_missing(r))
        ratio = missing / len(applicable)
        limit = check.limit_selector(cfg)
        passed = limit is None or ratio <= limit
        results.append(
            CheckResult(
                label=check.label,
                missing=missing,
                applicable=len(applicable),
                ratio=ratio,
                limit=limit,
                passed=passed,
            )
        )
        if not passed and limit is not None:
            violations.append(
                f"Proporção sem {check.label} ({ratio * 100:.1f}%) excede o "
                f"limite ({limit * 100:.1f}%)"
            )

    counts = tuple(
        (label, sum(1 for r in records if predicate(r)))
        for label, predicate in _COVERAGE_COUNTS
    )
    return CoverageReport(
        total_records=len(records),
        checks=tuple(results),
        counts=counts,
        violations=tuple(violations),
    )


def validate_coverage(
    records: list[InstanceRecord],
    config: CollectConfig | None = None,
) -> CoverageReport:
    """Loga relatório completo e levanta `CoverageError` com todas as violações."""
    report = evaluate_coverage(records, config=config)
    for result in report.checks:
        logger.info(
            "  sem %s: %d/%d (%.1f%%)",
            result.label,
            result.missing,
            result.applicable,
            result.ratio * 100,
        )
    for label, count in report.counts:
        logger.info("  %s: %d", label, count)

    if not report.ok:
        summary = "; ".join(report.violations)
        raise CoverageError(summary, violations=report.violations)
    return report
