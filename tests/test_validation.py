"""Testes para emr_instances.validation (cobertura e relatório completo)."""

from __future__ import annotations

import logging

import pytest

from emr_instances.collector import CollectedSources, build_records
from emr_instances.config import CollectConfig
from emr_instances.errors import CoverageError
from emr_instances.models import HardwareSpec, InstanceRecord
from emr_instances.sources.ec2 import empty_hardware
from emr_instances.validation import evaluate_coverage, validate_coverage

AS_OF = "2026-10-29T09:00:00+00:00"


def _full_hardware(
    *,
    ebs_only: bool = True,
    detailed_disks: bool = True,
    supports_spot: bool = True,
) -> HardwareSpec:
    hw = empty_hardware()
    hw.update(
        {
            "vcpu": 16,
            "cores": 16,
            "threads_per_core": 1,
            "smt_enabled": False,
            "memory_gb_hardware": 128.0,
            "architecture": "arm64",
            "supports_spot": supports_spot,
        }
    )
    if ebs_only:
        hw["storage"] = {
            "ebs_only": True,
            "local_nvme_ssd": False,
            "total_gb": None,
            "nvme": None,
            "disks": [],
        }
    else:
        hw["storage"] = {
            "ebs_only": False,
            "local_nvme_ssd": detailed_disks,
            "total_gb": 950 if detailed_disks else None,
            "nvme": "required" if detailed_disks else None,
            "disks": (
                [{"count": 1, "size_gb": 950, "type": "ssd"}] if detailed_disks else []
            ),
        }
    return hw


def _record(
    *,
    has_od: bool = True,
    has_spot: bool = True,
    has_fee: bool = True,
    has_yarn: bool = True,
    has_interruption: bool = True,
    has_az_id: bool = True,
    ebs_only: bool = True,
    detailed_disks: bool = True,
    supports_spot: bool = True,
) -> InstanceRecord:
    sources = CollectedSources(
        instances=[{"Type": "r8gd.4xlarge", "MemoryGB": 122.0}],
        hardware={
            "r8gd.4xlarge": _full_hardware(
                ebs_only=ebs_only,
                detailed_disks=detailed_disks,
                supports_spot=supports_spot,
            )
        },
        zones={"r8gd.4xlarge": ["sa-east-1a"]},
        products=(
            {
                "r8gd.4xlarge": {
                    "usd_hour": 1.86,
                    "processor_name": "Graviton4",
                    "family_category": "Memory optimized",
                    "normalization_factor": 32,
                }
            }
            if has_od
            else {}
        ),
        fees={"r8gd.4xlarge": 0.29} if has_fee else {},
        spot=(
            {
                "r8gd.4xlarge": {
                    "usd_hour": 0.75,
                    "az": "sa-east-1a",
                    "az_id": "sae1-az3" if has_az_id else None,
                }
            }
            if has_spot
            else {}
        ),
        interruption=(
            {"r8gd.4xlarge": {"savings_percent": 50, "interruption_rate": 2}}
            if has_interruption
            else {}
        ),
        yarn=(
            {
                "r8gd.4xlarge": {
                    "nodemanager_memory_mb": 116736,
                    "scheduler_max_allocation_mb": 116736,
                    "scheduler_min_allocation_mb": 1,
                }
            }
            if has_yarn
            else {}
        ),
        zone_ids={"sa-east-1a": "sae1-az3"} if has_az_id else {},
    )
    return build_records(sources, AS_OF)[0]


def test_validate_coverage_lista_vazia_aborta() -> None:
    """Regressão crítica: coleta vazia NÃO pode passar silenciosamente."""
    with pytest.raises(CoverageError, match="mínimo exigido") as exc_info:
        validate_coverage([])
    assert len(exc_info.value.violations) == 1


def test_validate_coverage_reporta_todas_as_violacoes_simultaneas(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Todas as checagens são avaliadas e logadas antes de levantar CoverageError."""
    records = [
        _record(has_od=False, has_fee=False, has_yarn=False, has_az_id=False)
        for _ in range(10)
    ]

    with (
        caplog.at_level(logging.INFO),
        pytest.raises(CoverageError) as exc_info,
    ):
        validate_coverage(records)

    violations = exc_info.value.violations
    assert any("preço on-demand" in v for v in violations)
    assert any("taxa do EMR" in v for v in violations)
    assert any("padrões de YARN" in v for v in violations)
    assert any("ID de AZ" in v for v in violations)
    # Verifica que contagens diagnósticas também apareceram no log completo
    assert "ARM64 (Graviton)" in caplog.text


def test_evaluate_coverage_respeita_applies_em_disco_local() -> None:
    records = [
        *(_record(ebs_only=True) for _ in range(90)),
        *(_record(ebs_only=False, detailed_disks=True) for _ in range(10)),
    ]
    report = evaluate_coverage(records)
    assert report.ok
    assert report.total_records == 100

    failing = [_record(ebs_only=False, detailed_disks=i >= 7) for i in range(100)]
    with pytest.raises(CoverageError, match="detalhe de disco local"):
        validate_coverage(failing)


def test_validate_coverage_aceita_config_customizada() -> None:
    records = [_record(has_od=i >= 10) for i in range(100)]
    with pytest.raises(CoverageError, match="preço on-demand"):
        validate_coverage(records, CollectConfig(max_missing_price_ratio=0.05))

    report = validate_coverage(records, CollectConfig(max_missing_price_ratio=0.15))
    assert report.ok


def test_validate_coverage_ignora_spot_para_instancias_sem_suporte_a_spot() -> None:
    """Instâncias com `supports_spot=False` não contam como falha de preço spot."""
    records = [
        *(_record(has_spot=True, supports_spot=True) for _ in range(5)),
        *(_record(has_spot=False, supports_spot=False) for _ in range(5)),
    ]
    report = validate_coverage(records)
    assert report.ok
    spot_check = next(c for c in report.checks if c.label == "preço spot")
    assert spot_check.applicable == 5
    assert spot_check.missing == 0
