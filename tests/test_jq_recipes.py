"""Valida todas as receitas `jq` documentadas em `docs/JQ_GUIDE.md`.

- Sempre valida estaticamente que todos os caminhos `.static.*`, `.pricing.*`,
  `.derived.*` e `.emr_yarn.*` usados nos filtros existem no JSON Schema v4.
- Quando o binário `jq` está disponível (sempre no CI `ubuntu-latest`, onde
  `REQUIRE_JQ=1` torna a execução obrigatória), executa cada receita contra
  fixtures reais validadas pelo Schema v4 e exige saída JSON válida e não vazia.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from emr_instances.derived import build_derived
from emr_instances.models import (
    InstanceRecord,
    Payload,
    PricingSpec,
    StaticSpec,
    YarnDefaults,
)
from emr_instances.schema import load_schema, validate_payload

_JQ_BLOCK_RE = re.compile(r"```jq\n(.*?)\n```", re.DOTALL)
_README_JQ_RE = re.compile(r"jq '([^']+)' instances_sa-east-1\.json", re.DOTALL)
_FIELD_PATH_RE = re.compile(r"\.(static|pricing|derived|emr_yarn)(?:\.[a-z0-9_]+)+")
_ROOT = Path(__file__).resolve().parent.parent
_JQ_GUIDE = _ROOT / "docs" / "JQ_GUIDE.md"
_README = _ROOT / "README.md"


def _make_record(
    *,
    instance_type: str,
    family: str,
    arch: str,
    vcpu: int,
    cores: int,
    threads: int,
    nvme_gb: int | None,
    yarn_mb: int,
    on_demand: float,
    emr_fee: float,
    spot_az1: float,
    spot_az3: float,
    interruption_rate: int,
) -> InstanceRecord:
    ebs_only = nvme_gb is None
    gen_match = re.match(r"^[a-z]+(\d+)", family)
    _, _, raw_size = instance_type.partition(".")
    static: StaticSpec = {
        "instance_family": family,
        "family_generation": int(gen_match.group(1)) if gen_match else None,
        "instance_size": raw_size or None,
        "vcpu": vcpu,
        "cores": cores,
        "threads_per_core": threads,
        "smt_enabled": threads > 1,
        "memory_gb_emr": 122.0,
        "memory_gb_hardware": 128.0,
        "architecture": "arm64" if arch == "arm64" else "x86_64",
        "processor_manufacturer": "AWS" if arch == "arm64" else "Intel",
        "processor_name": "AWS Graviton4" if arch == "arm64" else "Intel Xeon",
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
        "availability_zones": [
            {"az": "sa-east-1b", "az_id": "sae1-az1"},
            {"az": "sa-east-1a", "az_id": "sae1-az3"},
        ],
        "storage": {
            "ebs_only": ebs_only,
            "local_nvme_ssd": not ebs_only,
            "total_gb": nvme_gb,
            "nvme": None if ebs_only else "required",
            "disks": (
                [] if ebs_only else [{"count": 1, "size_gb": nvme_gb, "type": "ssd"}]
            ),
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
    cheapest_usd = min(spot_az1, spot_az3)
    cheapest_az = "sa-east-1b" if spot_az1 <= spot_az3 else "sa-east-1a"
    cheapest_az_id = "sae1-az1" if spot_az1 <= spot_az3 else "sae1-az3"
    pricing: PricingSpec = {
        "as_of": "2026-10-29T11:21:27+00:00",
        "on_demand_usd_hour": on_demand,
        "emr_fee_usd_hour": emr_fee,
        "spot": {
            "usd_hour": cheapest_usd,
            "az": cheapest_az,
            "az_id": cheapest_az_id,
        },
        "spot_by_az": [
            {
                "az": "sa-east-1b",
                "az_id": "sae1-az1",
                "current_usd_hour": spot_az1,
                "window_days": 30,
                "observed_days": 30.0,
                "min_usd_hour": round(spot_az1 * 0.9, 6),
                "mean_usd_hour": round(spot_az1 * 1.02, 6),
                "median_usd_hour": spot_az1,
                "p95_usd_hour": round(spot_az1 * 1.08, 6),
                "max_usd_hour": round(spot_az1 * 1.15, 6),
                "stddev_usd_hour": 0.03,
                "mean_7d_usd_hour": round(spot_az1 * 1.01, 6),
                "p95_7d_usd_hour": round(spot_az1 * 1.05, 6),
                "price_changes": 8,
            },
            {
                "az": "sa-east-1a",
                "az_id": "sae1-az3",
                "current_usd_hour": spot_az3,
                "window_days": 30,
                "observed_days": 30.0,
                "min_usd_hour": round(spot_az3 * 0.9, 6),
                "mean_usd_hour": round(spot_az3 * 1.02, 6),
                "median_usd_hour": spot_az3,
                "p95_usd_hour": round(spot_az3 * 1.08, 6),
                "max_usd_hour": round(spot_az3 * 1.15, 6),
                "stddev_usd_hour": 0.03,
                "mean_7d_usd_hour": round(spot_az3 * 1.01, 6),
                "p95_7d_usd_hour": round(spot_az3 * 1.05, 6),
                "price_changes": 6,
            },
        ],
        "spot_interruption": {
            "savings_percent": 55,
            "interruption_rate": interruption_rate,
        },
    }
    yarn: YarnDefaults = {
        "nodemanager_memory_mb": yarn_mb,
        "scheduler_max_allocation_mb": yarn_mb,
        "scheduler_min_allocation_mb": 1,
    }
    return {
        "instance_type": instance_type,
        "static": static,
        "pricing": pricing,
        "emr_yarn": yarn,
        "derived": build_derived(static, pricing, yarn),
    }


def _fixture_payloads() -> tuple[Payload, Payload]:
    sa_instances = [
        _make_record(
            instance_type="r8gd.4xlarge",
            family="r8gd",
            arch="arm64",
            vcpu=16,
            cores=16,
            threads=1,
            nvme_gb=950,
            yarn_mb=116736,
            on_demand=1.86,
            emr_fee=0.29,
            spot_az1=0.78,
            spot_az3=0.75,
            interruption_rate=1,
        ),
        _make_record(
            instance_type="r7i.4xlarge",
            family="r7i",
            arch="x86_64",
            vcpu=16,
            cores=8,
            threads=2,
            nvme_gb=None,
            yarn_mb=116736,
            on_demand=2.05,
            emr_fee=0.31,
            spot_az1=0.88,
            spot_az3=0.84,
            interruption_rate=0,
        ),
    ]
    us_instances = [
        _make_record(
            instance_type="r8gd.4xlarge",
            family="r8gd",
            arch="arm64",
            vcpu=16,
            cores=16,
            threads=1,
            nvme_gb=950,
            yarn_mb=116736,
            on_demand=1.20,
            emr_fee=0.22,
            spot_az1=0.50,
            spot_az3=0.48,
            interruption_rate=1,
        ),
        _make_record(
            instance_type="r7i.4xlarge",
            family="r7i",
            arch="x86_64",
            vcpu=16,
            cores=8,
            threads=2,
            nvme_gb=None,
            yarn_mb=116736,
            on_demand=1.35,
            emr_fee=0.24,
            spot_az1=0.55,
            spot_az3=0.52,
            interruption_rate=0,
        ),
    ]
    sa_payload: Payload = {
        "region": "sa-east-1",
        "release_label": "emr-7.14.0",
        "schema_version": 4,
        "generated_at": "2026-10-29T11:22:54+00:00",
        "az_map": {"sa-east-1b": "sae1-az1", "sa-east-1a": "sae1-az3"},
        "ebs_gp3_usd_per_gb_month": 0.152,
        "instance_count": len(sa_instances),
        "instances": sa_instances,
    }
    us_payload: Payload = {
        "region": "us-east-1",
        "release_label": "emr-7.14.0",
        "schema_version": 4,
        "generated_at": "2026-10-29T11:22:54+00:00",
        "az_map": {"us-east-1a": "use1-az1", "us-east-1b": "use1-az2"},
        "ebs_gp3_usd_per_gb_month": 0.08,
        "instance_count": len(us_instances),
        "instances": us_instances,
    }
    validate_payload(sa_payload)
    validate_payload(us_payload)
    return sa_payload, us_payload


def _schema_paths() -> set[str]:
    """Extrai todos os caminhos `.secao.campo...` válidos do JSON Schema v4."""
    schema = load_schema()
    defs = schema["$defs"]
    valid: set[str] = set()

    def walk(node: dict[str, object], prefix: str) -> None:
        if "$ref" in node and isinstance(node["$ref"], str):
            ref_name = node["$ref"].rsplit("/", 1)[-1]
            walk(defs[ref_name], prefix)
            return
        if "anyOf" in node and isinstance(node["anyOf"], list):
            for option in node["anyOf"]:
                if isinstance(option, dict) and option.get("type") != "null":
                    walk(option, prefix)
            return
        props = node.get("properties")
        if isinstance(props, dict):
            for key, child in props.items():
                path = f"{prefix}.{key}"
                valid.add(path)
                if isinstance(child, dict):
                    walk(child, path)

    record_props = defs["InstanceRecord"]["properties"]
    for section in ("static", "pricing", "derived", "emr_yarn"):
        walk(record_props[section], f".{section}")
    return valid


def _extract_recipes() -> list[str]:
    text = _JQ_GUIDE.read_text(encoding="utf-8")
    return [match.group(1).strip() for match in _JQ_BLOCK_RE.finditer(text)]


def _extract_readme_recipes() -> list[str]:
    text = _README.read_text(encoding="utf-8")
    return [match.group(1).strip() for match in _README_JQ_RE.finditer(text)]


def test_jq_guide_referencia_apenas_campos_existentes_no_schema_v4() -> None:
    recipes = _extract_recipes()
    assert len(recipes) >= 8
    readme_recipes = _extract_readme_recipes()
    assert len(readme_recipes) >= 3
    valid_paths = _schema_paths()

    for source, items in (
        ("docs/JQ_GUIDE.md", recipes),
        ("README.md", readme_recipes),
    ):
        for idx, recipe in enumerate(items, start=1):
            for match in _FIELD_PATH_RE.finditer(recipe):
                path = match.group(0)
                assert path in valid_paths, (
                    f"Receita #{idx} em {source} referencia campo inexistente: {path}"
                )


def test_jq_guide_receitas_executam_contra_fixtures_reais(tmp_path: Path) -> None:
    jq_bin = shutil.which("jq")
    if jq_bin is None:
        if os.environ.get("REQUIRE_JQ") == "1":
            pytest.fail(
                "REQUIRE_JQ=1 definido, mas binário `jq` não encontrado no PATH"
            )
        pytest.skip("Binário `jq` não instalado localmente (validado no CI)")

    sa_payload, us_payload = _fixture_payloads()
    sa_file = tmp_path / "instances_sa-east-1.json"
    us_file = tmp_path / "instances_us-east-1.json"
    sa_file.write_text(json.dumps(sa_payload), encoding="utf-8")
    us_file.write_text(json.dumps(us_payload), encoding="utf-8")

    all_recipes = [
        *[("docs/JQ_GUIDE.md", i, r) for i, r in enumerate(_extract_recipes(), 1)],
        *[("README.md", i, r) for i, r in enumerate(_extract_readme_recipes(), 1)],
    ]
    for source, idx, recipe in all_recipes:
        cmd = [jq_bin]
        if "--slurpfile us" in recipe:
            cmd.extend(["--slurpfile", "us", str(us_file)])
        cmd.extend([recipe, str(sa_file)])

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603
        assert proc.returncode == 0, (
            f"Receita jq #{idx} ({source}) falhou (exit {proc.returncode}): "
            f"{proc.stderr}"
        )
        parsed = json.loads(proc.stdout)
        assert isinstance(parsed, list), (
            f"Receita jq #{idx} ({source}) não retornou lista"
        )
        assert len(parsed) >= 1, (
            f"Receita jq #{idx} ({source}) retornou resultado vazio: {parsed!r}"
        )
