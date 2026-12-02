"""Testes para emr_instances.sources.spot (unitários, Stubber e Hypothesis)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import boto3
import pytest
import requests
from botocore.stub import Stubber
from hypothesis import given, settings
from hypothesis import strategies as st

from emr_instances.errors import SourceFetchError, SourceFormatError
from emr_instances.sources import spot

NOW = datetime(2026, 10, 29, 12, 0, tzinfo=UTC)

ZONE_IDS = {
    "sa-east-1a": "sae1-az3",
    "sa-east-1b": "sae1-az1",
    "sa-east-1c": "sae1-az2",
}


def _ago(days: float) -> datetime:
    return NOW - timedelta(days=days)


def _entry(
    instance_type: str, az: str, price: str, timestamp: datetime
) -> dict[str, Any]:
    return {
        "InstanceType": instance_type,
        "AvailabilityZone": az,
        "AvailabilityZoneId": ZONE_IDS[az],
        "SpotPrice": price,
        "Timestamp": timestamp,
    }


def _ec2_with(entries: list[dict[str, Any]]) -> tuple[MagicMock, MagicMock]:
    mock_ec2 = MagicMock()
    paginator = MagicMock()
    mock_ec2.get_paginator.return_value = paginator

    def paginate(**kwargs: Any) -> list[dict[str, Any]]:
        az_filter = kwargs.get("AvailabilityZone")
        filtered = (
            [e for e in entries if e["AvailabilityZone"] == az_filter]
            if az_filter is not None
            else entries
        )
        return [{"SpotPriceHistory": filtered}]

    paginator.paginate.side_effect = paginate
    return mock_ec2, paginator


def test_spot_price_history_ordena_cronologicamente_e_resolve_empate_timestamp() -> (
    None
):
    """API vem decrescente; no empate de timestamp, o registro mais recente vence."""
    same_ts = _ago(1)
    mock_ec2, _ = _ec2_with(
        [
            _entry("m5.large", "sa-east-1a", "0.065", same_ts),
            _entry("m5.large", "sa-east-1a", "0.060", same_ts),
            _entry("m5.large", "sa-east-1a", "0.048", _ago(3)),
        ]
    )

    series, zone_ids = spot.spot_price_history(mock_ec2, now=NOW)
    assert series["m5.large"]["sa-east-1a"] == [
        (_ago(3), 0.048),
        (same_ts, 0.060),
        (same_ts, 0.065),
    ]
    assert zone_ids == {"sa-east-1a": "sae1-az3"}


def test_spot_price_history_paralelo_por_az_e_az_unica() -> None:
    """Particiona consultas por AZ em paralelo e une o resultado completo."""
    entries = [
        _entry("m5.large", "sa-east-1a", "0.055", _ago(1)),
        _entry("m5.large", "sa-east-1b", "0.048", _ago(1)),
        _entry("m5.large", "sa-east-1c", "0.052", _ago(2)),
    ]
    mock_ec2, paginator = _ec2_with(entries)

    series, zone_ids = spot.spot_price_history(
        mock_ec2,
        now=NOW,
        availability_zones=["sa-east-1a", "sa-east-1b", "sa-east-1c"],
    )
    assert set(series["m5.large"]) == {"sa-east-1a", "sa-east-1b", "sa-east-1c"}
    assert zone_ids == ZONE_IDS
    called_azs = {
        call.kwargs["AvailabilityZone"] for call in paginator.paginate.call_args_list
    }
    assert called_azs == {"sa-east-1a", "sa-east-1b", "sa-east-1c"}

    # Com uma única AZ, faz chamada direta com filtro de AZ sem pool
    mock_single, pag_single = _ec2_with(entries)
    series_one, _ = spot.spot_price_history(
        mock_single, now=NOW, availability_zones=["sa-east-1b"]
    )
    assert list(series_one["m5.large"]) == ["sa-east-1b"]
    assert pag_single.paginate.call_args.kwargs["AvailabilityZone"] == "sa-east-1b"


def test_cheapest_current_desempata_por_az_id_canonico() -> None:
    """Empate de vigente e P95 desempata por `az_id`, não por `az` da conta."""
    series: spot.SpotSeries = {
        "m5.large": {
            "sa-east-1a": [(_ago(2), 0.05)],  # sae1-az3
            "sa-east-1b": [(_ago(2), 0.05)],  # sae1-az1 (vencedor canônico)
        }
    }
    stats = spot.az_statistics(series, now=NOW, zone_ids=ZONE_IDS)
    assert [s["az_id"] for s in stats["m5.large"]] == ["sae1-az1", "sae1-az3"]

    best = spot.cheapest_current(stats)["m5.large"]
    assert best == {"usd_hour": 0.05, "az": "sa-east-1b", "az_id": "sae1-az1"}


def test_az_statistics_calcula_tendencia_7d_e_limita_price_changes_a_janela() -> None:
    """Trocas fora da janela não contam; subjanela 7d reflete alta recente."""
    series: spot.SpotSeries = {
        "m5.large": {
            "sa-east-1a": [
                (_ago(60), 0.10),
                (_ago(45), 0.20),
                (_ago(35), 0.10),  # vigente ao abrir a janela de 30d
                (_ago(7), 0.20),  # subiu exatamente há 7 dias
                (_ago(3), 0.20),  # repetido: não conta
            ],
            "sa-east-1b": [],  # lista vazia não levanta IndexError
        }
    }
    stats = spot.az_statistics(series, now=NOW, days=30, zone_ids=ZONE_IDS)["m5.large"]
    assert len(stats) == 1
    st_az = stats[0]
    assert st_az["price_changes"] == 1
    assert st_az["observed_days"] == 30.0
    # Nos últimos 7d ficou 100% em 0.20; nos 30d ficou 23d em 0.10 e 7d em 0.20.
    assert st_az["mean_7d_usd_hour"] == 0.2
    assert st_az["p95_7d_usd_hour"] == 0.2
    assert st_az["mean_usd_hour"] == round((23 * 0.10 + 7 * 0.20) / 30, 6)

    # Quando days <= 7, mean_7d e p95_7d coincidem com a janela principal
    short_st = spot.az_statistics(series, now=NOW, days=5, zone_ids=ZONE_IDS)[
        "m5.large"
    ][0]
    assert short_st["observed_days"] == 5.0
    assert short_st["mean_7d_usd_hour"] == short_st["mean_usd_hour"]
    assert short_st["p95_7d_usd_hour"] == short_st["p95_usd_hour"]


def test_az_statistics_evento_em_now_preserva_invariante_min_current_max() -> None:
    """Mesmo com duração 0s no último evento em `now`, min <= current <= max vale."""
    series: spot.SpotSeries = {
        "m5.large": {
            "sa-east-1a": [(_ago(10), 0.20), (NOW, 0.05)],
        }
    }
    st_az = spot.az_statistics(series, now=NOW)["m5.large"][0]
    assert st_az["current_usd_hour"] == 0.05
    assert st_az["min_usd_hour"] == 0.05
    assert st_az["max_usd_hour"] == 0.20


def test_az_statistics_clock_skew_futuro_ignorado_quando_ha_passado() -> None:
    series: spot.SpotSeries = {
        "m5.large": {
            "sa-east-1a": [(_ago(5), 0.10), (NOW + timedelta(minutes=5), 0.99)],
        }
    }
    st_az = spot.az_statistics(series, now=NOW)["m5.large"][0]
    assert st_az["current_usd_hour"] == 0.10
    assert st_az["max_usd_hour"] == 0.10
    assert st_az["observed_days"] == 5.0


def test_interruption_frequency_sucesso_e_erros() -> None:
    session = MagicMock(spec=requests.Session)
    resp = MagicMock()
    resp.json.return_value = {
        "spot_advisor": {"sa-east-1": {"Linux": {"m5.large": {"s": 50, "r": 2}}}}
    }
    session.get.return_value = resp

    result = spot.interruption_frequency("sa-east-1", session=session)
    assert result == {"m5.large": {"savings_percent": 50, "interruption_rate": 2}}

    session.get.side_effect = requests.ConnectionError("offline")
    with pytest.raises(SourceFetchError, match="Spot Bid Advisor"):
        spot.interruption_frequency("sa-east-1", session=session)

    session.get.side_effect = None
    resp.json.side_effect = ValueError("bad json")
    with pytest.raises(SourceFormatError, match="JSON inválido"):
        spot.interruption_frequency("sa-east-1", session=session)

    resp.json.side_effect = None
    resp.json.return_value = {"spot_advisor": {"sa-east-1": {"Linux": {}}}}
    with pytest.raises(SourceFormatError, match="Linux"):
        spot.interruption_frequency("sa-east-1", session=session)

    resp.json.return_value = {
        "spot_advisor": {"sa-east-1": {"Linux": {"m5.large": {"s": 50, "r": 7}}}}
    }
    with pytest.raises(SourceFormatError, match="'r' inválido"):
        spot.interruption_frequency("sa-east-1", session=session)

    # Em Python bool é subclasse de int; ambos os campos devem rejeitar booleanos
    resp.json.return_value = {
        "spot_advisor": {"sa-east-1": {"Linux": {"m5.large": {"s": True, "r": 1}}}}
    }
    with pytest.raises(SourceFormatError, match="'s' inválido"):
        spot.interruption_frequency("sa-east-1", session=session)

    resp.json.return_value = {
        "spot_advisor": {"sa-east-1": {"Linux": {"m5.large": {"s": 50, "r": False}}}}
    }
    with pytest.raises(SourceFormatError, match="'r' inválido"):
        spot.interruption_frequency("sa-east-1", session=session)


def test_spot_contrato_botocore_stubber() -> None:
    client = boto3.client("ec2", region_name="sa-east-1")
    with Stubber(client) as stubber:
        stubber.add_response(
            "describe_spot_price_history",
            {
                "SpotPriceHistory": [
                    {
                        "InstanceType": "m5.large",
                        "AvailabilityZone": "sa-east-1a",
                        "AvailabilityZoneId": "sae1-az3",
                        "SpotPrice": "0.048000",
                        "Timestamp": _ago(1),
                    }
                ]
            },
            {
                "StartTime": _ago(30),
                "EndTime": NOW,
                "ProductDescriptions": ["Linux/UNIX"],
                "AvailabilityZone": "sa-east-1a",
            },
        )
        series, zids = spot.spot_price_history(
            client, now=NOW, days=30, availability_zones=["sa-east-1a"]
        )

    assert series["m5.large"]["sa-east-1a"] == [(_ago(1), 0.048)]
    assert zids == {"sa-east-1a": "sae1-az3"}


@settings(max_examples=80, deadline=None)
@given(
    raw_events=st.lists(
        st.tuples(
            st.floats(min_value=0.0, max_value=45.0, allow_nan=False),
            st.floats(min_value=0.0001, max_value=50.0, allow_nan=False),
        ),
        min_size=1,
        max_size=25,
    ),
    shift_days=st.integers(min_value=-365, max_value=365),
)
def test_window_stats_propriedades_matematicas_hypothesis(
    raw_events: list[tuple[float, float]],
    shift_days: int,
) -> None:
    """Invariantes estatísticas válidas para quaisquer séries temporais spot."""
    events = [(NOW - timedelta(days=age), round(price, 6)) for age, price in raw_events]
    st_az = spot.az_statistics({"m5.large": {"sa-east-1a": events}}, now=NOW, days=30)[
        "m5.large"
    ][0]

    assert st_az["min_usd_hour"] <= st_az["mean_usd_hour"] + 1e-6
    assert st_az["mean_usd_hour"] <= st_az["max_usd_hour"] + 1e-6
    assert st_az["min_usd_hour"] <= st_az["mean_7d_usd_hour"] + 1e-6
    assert st_az["mean_7d_usd_hour"] <= st_az["max_usd_hour"] + 1e-6
    assert st_az["min_usd_hour"] <= st_az["p95_7d_usd_hour"] <= st_az["max_usd_hour"]
    assert st_az["min_usd_hour"] <= st_az["median_usd_hour"] <= st_az["p95_usd_hour"]
    assert st_az["p95_usd_hour"] <= st_az["max_usd_hour"]
    assert st_az["min_usd_hour"] <= st_az["current_usd_hour"] <= st_az["max_usd_hour"]
    assert st_az["stddev_usd_hour"] >= 0.0
    assert st_az["price_changes"] >= 0
    assert 0.0 <= st_az["observed_days"] <= 30.0

    # Invariância por translação temporal
    delta = timedelta(days=shift_days)
    shifted_events = [(ts + delta, price) for ts, price in events]
    shifted = spot.az_statistics(
        {"m5.large": {"sa-east-1a": shifted_events}}, now=NOW + delta, days=30
    )["m5.large"][0]
    assert shifted == st_az
