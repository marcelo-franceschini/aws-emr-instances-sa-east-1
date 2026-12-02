"""Comparação semântica entre snapshots, mudanças estruturais e relatório Markdown."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

from emr_instances.models import Payload
from emr_instances.validation import CoverageReport

__all__ = [
    "InterruptionChange",
    "PayloadDiff",
    "PriceChange",
    "diff_payloads",
    "payloads_semantically_equal",
    "render_summary_markdown",
]


@dataclass(frozen=True, slots=True)
class PriceChange:
    """Variação de preço (Spot total, On-Demand ou taxa EMR) entre dois snapshots."""

    instance_type: str
    previous_usd_hour: float
    current_usd_hour: float
    delta_percent: float


@dataclass(frozen=True, slots=True)
class InterruptionChange:
    """Mudança na faixa de interrupção do Spot Bid Advisor (0..4)."""

    instance_type: str
    previous_rate: int
    current_rate: int


@dataclass(frozen=True, slots=True)
class PayloadDiff:
    """Resumo semântico das diferenças entre o snapshot anterior e o atual."""

    previous_release: str | None
    current_release: str
    added_instances: tuple[str, ...]
    removed_instances: tuple[str, ...]
    top_spot_movers: tuple[PriceChange, ...]
    semantically_changed: bool
    ebs_gp3_change: tuple[float | None, float | None] | None = None
    on_demand_changes: tuple[PriceChange, ...] = ()
    emr_fee_changes: tuple[PriceChange, ...] = ()
    interruption_changes: tuple[InterruptionChange, ...] = ()


def _is_number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _price_change(
    instance_type: str, previous_val: object, current_val: float | None
) -> PriceChange | None:
    if (
        _is_number(previous_val)
        and previous_val > 0
        and current_val is not None
        and current_val != previous_val
    ):
        prev_float = float(previous_val)
        delta_pct = round(((current_val - prev_float) / prev_float) * 100.0, 2)
        return PriceChange(
            instance_type=instance_type,
            previous_usd_hour=prev_float,
            current_usd_hour=current_val,
            delta_percent=delta_pct,
        )
    return None


def _strip_volatile_timestamps(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Remove apenas timestamps de execução (`generated_at` e `pricing.as_of`)."""
    normalized: dict[str, Any] = {
        key: value for key, value in payload.items() if key != "generated_at"
    }
    raw_instances = payload.get("instances")
    if isinstance(raw_instances, list):
        cleaned_instances: list[Any] = []
        for record in raw_instances:
            if isinstance(record, Mapping):
                rec_copy = dict(record)
                pricing = rec_copy.get("pricing")
                if isinstance(pricing, Mapping):
                    rec_copy["pricing"] = {
                        k: v for k, v in pricing.items() if k != "as_of"
                    }
                cleaned_instances.append(rec_copy)
            else:
                cleaned_instances.append(record)
        normalized["instances"] = cleaned_instances
    return normalized


def payloads_semantically_equal(
    previous: Mapping[str, Any], current: Mapping[str, Any]
) -> bool:
    """True se dois payloads forem iguais ignorando `generated_at` e `pricing.as_of`."""
    return _strip_volatile_timestamps(previous) == _strip_volatile_timestamps(current)


def diff_payloads(
    previous: Mapping[str, Any] | None,
    current: Payload,
    *,
    top_n: int = 10,
) -> PayloadDiff:
    """Calcula diferenças operacionais e estruturais entre snapshots."""
    if previous is None:
        return PayloadDiff(
            previous_release=None,
            current_release=current["release_label"],
            added_instances=tuple(r["instance_type"] for r in current["instances"]),
            removed_instances=(),
            top_spot_movers=(),
            semantically_changed=True,
        )

    prev_instances: dict[str, Mapping[str, Any]] = {}
    for item in previous.get("instances", []):
        if isinstance(item, Mapping) and isinstance(item.get("instance_type"), str):
            prev_instances[item["instance_type"]] = item

    curr_instances = {r["instance_type"]: r for r in current["instances"]}
    added = tuple(sorted(set(curr_instances) - set(prev_instances)))
    removed = tuple(sorted(set(prev_instances) - set(curr_instances)))

    spot_movers: list[PriceChange] = []
    od_changes: list[PriceChange] = []
    fee_changes: list[PriceChange] = []
    rate_changes: list[InterruptionChange] = []

    for instance_type, curr in curr_instances.items():
        prev = prev_instances.get(instance_type)
        if prev is None:
            continue

        prev_derived = prev.get("derived")
        if isinstance(prev_derived, Mapping):
            spot_delta = _price_change(
                instance_type,
                prev_derived.get("total_spot_usd_hour"),
                curr["derived"]["total_spot_usd_hour"],
            )
            if spot_delta is not None:
                spot_movers.append(spot_delta)

        prev_pricing = prev.get("pricing")
        if isinstance(prev_pricing, Mapping):
            od_delta = _price_change(
                instance_type,
                prev_pricing.get("on_demand_usd_hour"),
                curr["pricing"]["on_demand_usd_hour"],
            )
            if od_delta is not None:
                od_changes.append(od_delta)

            fee_delta = _price_change(
                instance_type,
                prev_pricing.get("emr_fee_usd_hour"),
                curr["pricing"]["emr_fee_usd_hour"],
            )
            if fee_delta is not None:
                fee_changes.append(fee_delta)

            prev_int = prev_pricing.get("spot_interruption")
            curr_int = curr["pricing"]["spot_interruption"]
            if isinstance(prev_int, Mapping) and curr_int is not None:
                prev_rate = prev_int.get("interruption_rate")
                curr_rate = curr_int["interruption_rate"]
                if (
                    isinstance(prev_rate, int)
                    and not isinstance(prev_rate, bool)
                    and curr_rate is not None
                    and curr_rate != prev_rate
                ):
                    rate_changes.append(
                        InterruptionChange(
                            instance_type=instance_type,
                            previous_rate=prev_rate,
                            current_rate=curr_rate,
                        )
                    )

    spot_movers.sort(key=lambda m: abs(m.delta_percent), reverse=True)
    od_changes.sort(key=lambda m: abs(m.delta_percent), reverse=True)
    fee_changes.sort(key=lambda m: abs(m.delta_percent), reverse=True)
    rate_changes.sort(
        key=lambda c: (-abs(c.current_rate - c.previous_rate), c.instance_type)
    )

    prev_gp3_raw = previous.get("ebs_gp3_usd_per_gb_month")
    prev_gp3 = float(prev_gp3_raw) if _is_number(prev_gp3_raw) else None
    curr_gp3 = current["ebs_gp3_usd_per_gb_month"]
    ebs_gp3_change = (prev_gp3, curr_gp3) if prev_gp3 != curr_gp3 else None

    changed = not payloads_semantically_equal(previous, current)
    prev_release = previous.get("release_label")
    return PayloadDiff(
        previous_release=prev_release if isinstance(prev_release, str) else None,
        current_release=current["release_label"],
        added_instances=added,
        removed_instances=removed,
        top_spot_movers=tuple(spot_movers[:top_n]),
        semantically_changed=changed,
        ebs_gp3_change=ebs_gp3_change,
        on_demand_changes=tuple(od_changes[:top_n]),
        emr_fee_changes=tuple(fee_changes[:top_n]),
        interruption_changes=tuple(rate_changes[:top_n]),
    )


def _append_price_table(
    lines: list[str], title: str, changes: tuple[PriceChange, ...]
) -> None:
    if not changes:
        return
    lines.extend(
        [
            f"#### {title}",
            "",
            "| Tipo | Anterior (USD/h) | Atual (USD/h) | Variação |",
            "| --- | ---: | ---: | ---: |",
        ]
    )
    for mover in changes:
        sign = "+" if mover.delta_percent > 0 else ""
        lines.append(
            f"| `{mover.instance_type}` | {mover.previous_usd_hour:.6f} | "
            f"{mover.current_usd_hour:.6f} | {sign}{mover.delta_percent:.2f}% |"
        )
    lines.append("")


def render_summary_markdown(
    payload: Payload,
    report: CoverageReport,
    *,
    diff: PayloadDiff | None = None,
    durations_seconds: Mapping[str, float] | None = None,
    written: bool = True,
) -> str:
    """Renderiza resumo operacional em Markdown (ex.: `$GITHUB_STEP_SUMMARY`)."""
    lines: list[str] = [
        f"## EMR Instances — `{payload['region']}` (`{payload['release_label']}`)",
        "",
        f"- **Schema:** v{payload['schema_version']}",
        f"- **Instâncias:** {payload['instance_count']}",
        f"- **Gerado em (UTC):** `{payload['generated_at']}`",
        "- **EBS gp3 referência:** "
        + (
            f"`${payload['ebs_gp3_usd_per_gb_month']:.4f}/GB-mês`"
            if payload["ebs_gp3_usd_per_gb_month"] is not None
            else "`null`"
        ),
        f"- **Arquivo atualizado:** "
        f"{'sim' if written else 'não (sem mudança semântica)'}",
        "",
    ]

    if diff is not None:
        lines.append("### Diferenças em relação ao snapshot anterior")
        lines.append("")
        if diff.previous_release and diff.previous_release != diff.current_release:
            lines.append(
                f"- **Release EMR:** "
                f"`{diff.previous_release}` → `{diff.current_release}`"
            )
        if diff.ebs_gp3_change is not None:
            prev_gp3, curr_gp3 = diff.ebs_gp3_change
            prev_s = f"${prev_gp3:.4f}" if prev_gp3 is not None else "null"
            curr_s = f"${curr_gp3:.4f}" if curr_gp3 is not None else "null"
            lines.append(f"- **EBS gp3 (USD/GB-mês):** `{prev_s}` → `{curr_s}`")
        lines.append(f"- **Adicionadas:** {len(diff.added_instances)}")
        lines.append(f"- **Removidas:** {len(diff.removed_instances)}")
        if diff.added_instances and len(diff.added_instances) <= 20:
            joined = ", ".join(f"`{t}`" for t in diff.added_instances)
            lines.append(f"  - Novos tipos: {joined}")
        if diff.removed_instances and len(diff.removed_instances) <= 20:
            joined = ", ".join(f"`{t}`" for t in diff.removed_instances)
            lines.append(f"  - Removidos: {joined}")
        lines.append("")

        _append_price_table(
            lines,
            "Alterações estruturais — Preço On-Demand (EC2)",
            diff.on_demand_changes,
        )
        _append_price_table(
            lines,
            "Alterações estruturais — Taxa horária do EMR",
            diff.emr_fee_changes,
        )
        if diff.interruption_changes:
            lines.extend(
                [
                    "#### Alterações estruturais — Faixa de interrupção Spot (0..4)",
                    "",
                    "| Tipo | Anterior | Atual |",
                    "| --- | ---: | ---: |",
                    *(
                        f"| `{change.instance_type}` | {change.previous_rate} | "
                        f"{change.current_rate} |"
                        for change in diff.interruption_changes
                    ),
                    "",
                ]
            )

        _append_price_table(
            lines,
            "Maiores variações de custo total Spot (EC2 + EMR)",
            diff.top_spot_movers,
        )

    lines.extend(
        [
            "### Cobertura das fontes",
            "",
            "| Checagem | Ausentes | Aplicáveis | Taxa | Limite |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for check in report.checks:
        limit_str = (
            f"{check.limit * 100:.1f}%" if check.limit is not None else "diagnóstico"
        )
        lines.append(
            f"| {check.label} | {check.missing} | {check.applicable} | "
            f"{check.ratio * 100:.1f}% | {limit_str} |"
        )
    lines.append("")

    if durations_seconds:
        lines.extend(
            [
                "### Duração por fonte",
                "",
                "| Fonte | Duração (s) |",
                "| --- | ---: |",
            ]
        )
        for name, secs in sorted(
            durations_seconds.items(), key=lambda item: item[1], reverse=True
        ):
            lines.append(f"| `{name}` | {secs:.2f} |")
        lines.append("")

    return "\n".join(lines)
