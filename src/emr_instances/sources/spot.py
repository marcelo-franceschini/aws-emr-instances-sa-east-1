"""Preço spot (ec2:DescribeSpotPriceHistory) e interrupção (Spot Bid Advisor)."""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import TYPE_CHECKING

import requests

from emr_instances.config import HTTP_TIMEOUT_SECONDS, SPOT_HISTORY_DAYS
from emr_instances.errors import SourceFetchError, SourceFormatError
from emr_instances.http import build_http_session
from emr_instances.models import SpotAzStats, SpotInfo, SpotInterruption

if TYPE_CHECKING:
    from mypy_boto3_ec2 import EC2Client

__all__ = [
    "SPOT_ADVISOR_URL",
    "SpotSeries",
    "ZoneIds",
    "az_statistics",
    "cheapest_current",
    "interruption_frequency",
    "spot_price_history",
]

logger = logging.getLogger(__name__)

SPOT_ADVISOR_URL = "https://spot-bid-advisor.s3.amazonaws.com/spot-advisor-data.json"
_SHORT_WINDOW_DAYS = 7

# {instance_type: {az: [(instante do registro, preço USD/h), ...]}}, em ordem
# cronológica. Não são amostras regulares: a AWS grava o preço em intervalos
# irregulares e muitas vezes repete o valor do registro anterior.
SpotSeries = dict[str, dict[str, list[tuple[datetime, float]]]]

# {nome da AZ: ID da AZ}, por exemplo {"sa-east-1a": "sae1-az1"}.
ZoneIds = dict[str, str]


def _fetch_spot_stream(
    ec2: EC2Client,
    start_time: datetime,
    end_time: datetime,
    availability_zone: str | None = None,
) -> tuple[SpotSeries, ZoneIds]:
    """Pagina `DescribeSpotPriceHistory` para toda a região ou uma única AZ."""
    series: SpotSeries = {}
    zone_ids: ZoneIds = {}
    paginator = ec2.get_paginator("describe_spot_price_history")
    if availability_zone is not None:
        pages = paginator.paginate(
            StartTime=start_time,
            EndTime=end_time,
            ProductDescriptions=["Linux/UNIX"],
            AvailabilityZone=availability_zone,
        )
    else:
        pages = paginator.paginate(
            StartTime=start_time,
            EndTime=end_time,
            ProductDescriptions=["Linux/UNIX"],
        )

    for page in pages:
        for entry in page["SpotPriceHistory"]:
            zone = entry["AvailabilityZone"]
            by_az = series.setdefault(entry["InstanceType"], {})
            by_az.setdefault(zone, []).append(
                (entry["Timestamp"], float(entry["SpotPrice"]))
            )
            if zone_id := entry.get("AvailabilityZoneId"):
                zone_ids[zone] = zone_id

    for by_az in series.values():
        for events in by_az.values():
            events.reverse()
            events.sort(key=lambda event: event[0])
    return series, zone_ids


def spot_price_history(
    ec2: EC2Client,
    now: datetime | None = None,
    days: int = SPOT_HISTORY_DAYS,
    *,
    availability_zones: Sequence[str] | None = None,
    max_workers: int = 4,
) -> tuple[SpotSeries, ZoneIds]:
    """Baixa o histórico spot de todas as instâncias e AZs na janela.

    Quando `availability_zones` é informada com múltiplas AZs, dispara um
    paginador concorrente por AZ (dividindo o principal gargalo sequencial da
    coleta pelo número de AZs da região). Sem `availability_zones`, faz uma
    única varredura regional.

    A API devolve eventos em ordem decrescente de tempo; revertemos cada lista
    antes da ordenação estável por timestamp para que, em caso raro de empate
    de timestamp, o evento mais recente segundo a API permaneça por último.
    """
    now = now or datetime.now(UTC)
    start_time = now - timedelta(days=days)
    zones = sorted(set(availability_zones)) if availability_zones else []

    if not zones:
        return _fetch_spot_stream(ec2, start_time, now)
    if len(zones) == 1:
        return _fetch_spot_stream(ec2, start_time, now, availability_zone=zones[0])

    merged_series: SpotSeries = {}
    merged_zone_ids: ZoneIds = {}
    workers = max(1, min(len(zones), max_workers))
    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = [
            executor.submit(_fetch_spot_stream, ec2, start_time, now, az)
            for az in zones
        ]
        for future in as_completed(futures):
            az_series, az_zone_ids = future.result()
            merged_zone_ids.update(az_zone_ids)
            for instance_type, by_az in az_series.items():
                target = merged_series.setdefault(instance_type, {})
                target.update(by_az)
    except BaseException:
        executor.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        executor.shutdown(wait=True)
    return merged_series, merged_zone_ids


def cheapest_current(stats: dict[str, list[SpotAzStats]]) -> dict[str, SpotInfo]:
    """Mapeia {instance_type: SpotInfo} com o menor preço vigente entre as AZs.

    No empate do vigente fica a AZ de menor P95; persistindo o empate, o menor
    `az_id` canônico (com fallback para `az`), garantindo determinismo entre
    contas AWS diferentes.
    """
    cheapest: dict[str, SpotInfo] = {}
    for instance_type, by_az in stats.items():
        if not by_az:
            continue
        best = min(
            by_az,
            key=lambda s: (
                s["current_usd_hour"],
                s["p95_usd_hour"],
                s["az_id"] or s["az"],
            ),
        )
        cheapest[instance_type] = {
            "usd_hour": best["current_usd_hour"],
            "az": best["az"],
            "az_id": best["az_id"],
        }
    return cheapest


def az_statistics(
    series: SpotSeries,
    now: datetime | None = None,
    days: int = SPOT_HISTORY_DAYS,
    *,
    zone_ids: ZoneIds | None = None,
) -> dict[str, list[SpotAzStats]]:
    """Mapeia {instance_type: [SpotAzStats por AZ]}.

    A lista de AZs sai ordenada de forma determinística por `(az_id, az)` para
    manter consistência entre contas AWS distintas. AZs com lista de eventos
    vazia são ignoradas sem levantar `IndexError`.
    """
    now = now or datetime.now(UTC)
    zone_ids = zone_ids or {}
    window_start = now - timedelta(days=days)
    short_window_start = now - timedelta(days=min(_SHORT_WINDOW_DAYS, days))
    result: dict[str, list[SpotAzStats]] = {}
    for instance_type, by_az in series.items():
        az_stats = [
            _window_stats(
                az,
                zone_ids.get(az),
                events,
                window_start,
                short_window_start,
                now,
                days,
            )
            for az, events in by_az.items()
            if events
        ]
        az_stats.sort(key=lambda s: (s["az_id"] or "", s["az"]))
        result[instance_type] = az_stats
    return result


def _weighted_segments(
    effective: list[tuple[datetime, float]],
    window_start: datetime,
    now: datetime,
    fallback_price: float,
) -> list[tuple[float, float]]:
    """Segmentos `(preço, segundos)` ativos dentro de `[window_start, now]`."""
    weighted: list[tuple[float, float]] = []
    for index, (timestamp, price) in enumerate(effective):
        start = max(timestamp, window_start)
        end = min(effective[index + 1][0], now) if index + 1 < len(effective) else now
        seconds = (end - start).total_seconds()
        if seconds > 0:
            weighted.append((price, seconds))
    return weighted or [(fallback_price, 1.0)]


def _weighted_quantiles(
    weighted: list[tuple[float, float]],
    quantiles: Sequence[float],
    total_weight: float,
) -> list[float]:
    """Calcula múltiplos quantis ponderados numa única ordenação e varredura."""
    ordered = sorted(weighted, key=lambda pair: pair[0])
    targets = [q * total_weight for q in quantiles]
    results: list[float] = []
    cumulative = 0.0
    q_idx = 0
    for price, weight in ordered:
        cumulative += weight
        while q_idx < len(targets) and cumulative >= targets[q_idx]:
            results.append(price)
            q_idx += 1
        if q_idx == len(targets):
            break
    while len(results) < len(targets):
        results.append(ordered[-1][0])
    return results


def _window_stats(
    az: str,
    az_id: str | None,
    events: list[tuple[datetime, float]],
    window_start: datetime,
    short_window_start: datetime,
    now: datetime,
    days: int,
) -> SpotAzStats:
    """Estatísticas ponderadas pelo tempo de vigência de cada preço na janela.

    - Eventos posteriores a `now` (clock skew) são descartados quando há eventos
      até `now`; caso contrário, usa-se o último evento como peso 1.
    - `price_changes` conta apenas transições efetivas dentro da janela (a
      partir do preço vigente em `window_start`, ignorando trocas anteriores).
    - `min_usd_hour` e `max_usd_hour` incluem o preço vigente (`current_usd_hour`)
      mesmo quando o último evento ocorre exatamente em `now` (duração 0s),
      preservando sempre a invariante `min <= current <= max`.
    - `mean_7d_usd_hour` e `p95_7d_usd_hour` resumem a subjanela recente de
      `min(7, days)` dias a partir do mesmo histórico em memória.
    """
    ordered = sorted(events, key=lambda event: event[0])
    up_to_now = [event for event in ordered if event[0] <= now]
    effective = up_to_now if up_to_now else [ordered[-1]]

    current_price = effective[-1][1]

    weighted = _weighted_segments(effective, window_start, now, current_price)
    total = sum(weight for _, weight in weighted)
    mean = sum(price * weight for price, weight in weighted) / total
    variance = max(
        0.0,
        sum(weight * (price - mean) ** 2 for price, weight in weighted) / total,
    )
    median, p95 = _weighted_quantiles(weighted, (0.5, 0.95), total)

    if short_window_start == window_start:
        mean_7d = mean
        p95_7d = p95
    else:
        weighted_7d = _weighted_segments(
            effective, short_window_start, now, current_price
        )
        total_7d = sum(weight for _, weight in weighted_7d)
        mean_7d = sum(price * weight for price, weight in weighted_7d) / total_7d
        (p95_7d,) = _weighted_quantiles(weighted_7d, (0.95,), total_7d)

    prices = [price for price, _ in weighted]
    prices.append(current_price)

    # Série efetiva na janela: último preço válido em ou antes de window_start
    # (se existir) seguido pelos eventos estritamente dentro da janela.
    before_window = [event for event in effective if event[0] <= window_start]
    in_window = [event for event in effective if event[0] > window_start]
    window_sequence = ([before_window[-1]] if before_window else []) + in_window
    changes = sum(
        1 for (_, before), (_, after) in pairwise(window_sequence) if after != before
    )

    # Dias efetivos de histórico observado dentro de [window_start, now].
    first_ts = effective[0][0]
    if first_ts <= window_start:
        observed_days = float(days)
    else:
        observed_days = round(
            min(float(days), max(0.0, (now - first_ts).total_seconds() / 86400.0)),
            2,
        )

    return {
        "az": az,
        "az_id": az_id,
        "current_usd_hour": round(current_price, 6),
        "window_days": days,
        "observed_days": observed_days,
        "min_usd_hour": round(min(prices), 6),
        "mean_usd_hour": round(mean, 6),
        "median_usd_hour": round(median, 6),
        "p95_usd_hour": round(p95, 6),
        "max_usd_hour": round(max(prices), 6),
        "stddev_usd_hour": round(math.sqrt(variance), 6),
        "mean_7d_usd_hour": round(mean_7d, 6),
        "p95_7d_usd_hour": round(p95_7d, 6),
        "price_changes": changes,
    }


def interruption_frequency(
    region: str,
    *,
    session: requests.Session | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> dict[str, SpotInterruption]:
    """Mapeia {instance_type: SpotInterruption} com savings e taxa de interrupção.

    Usa sessão HTTP com retry exponencial. Falhas de rede/HTTP levantam
    `SourceFetchError`; mudanças de formato do JSON levantam `SourceFormatError`.
    """
    owns_session = session is None
    http = session or build_http_session()
    try:
        response = http.get(SPOT_ADVISOR_URL, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise SourceFetchError(
            f"Erro ao buscar dados do Spot Bid Advisor ({SPOT_ADVISOR_URL}): {exc}"
        ) from exc
    finally:
        if owns_session:
            http.close()

    try:
        advisor = response.json()
    except ValueError as exc:
        raise SourceFormatError(
            f"Spot Bid Advisor retornou JSON inválido: {exc}"
        ) from exc

    if not isinstance(advisor, dict):
        raise SourceFormatError("Spot Bid Advisor retornou raiz não-objeto")
    spot_advisor = advisor.get("spot_advisor")
    if not isinstance(spot_advisor, dict):
        raise SourceFormatError("Spot Bid Advisor sem chave esperada 'spot_advisor'")
    region_data = spot_advisor.get(region)
    if not isinstance(region_data, dict):
        raise SourceFormatError(f"Spot Bid Advisor sem dados para a região {region!r}")
    linux_data = region_data.get("Linux")
    if not isinstance(linux_data, dict) or not linux_data:
        raise SourceFormatError(
            f"Spot Bid Advisor sem tabela 'Linux' válida para a região {region!r}"
        )

    data: dict[str, SpotInterruption] = {}
    for instance_type, metrics in linux_data.items():
        if not isinstance(metrics, dict):
            raise SourceFormatError(
                f"Spot Bid Advisor com entrada inválida para {instance_type!r}"
            )
        savings = metrics.get("s")
        rate = metrics.get("r")
        if savings is not None and (
            isinstance(savings, bool) or not isinstance(savings, int)
        ):
            raise SourceFormatError(
                f"Spot Bid Advisor com 's' inválido para {instance_type!r}: {savings!r}"
            )
        if rate is not None and (
            isinstance(rate, bool) or not isinstance(rate, int) or not 0 <= rate <= 4
        ):
            raise SourceFormatError(
                f"Spot Bid Advisor com 'r' inválido para {instance_type!r}: {rate!r}"
            )
        data[str(instance_type)] = {
            "savings_percent": savings,
            "interruption_rate": rate,
        }
    return data
