"""Testes para emr_instances.config e emr_instances.http."""

from __future__ import annotations

import pytest
from requests.adapters import HTTPAdapter

from emr_instances.config import CollectConfig, default_output_file
from emr_instances.http import DEFAULT_USER_AGENT, build_http_session


def test_default_output_file() -> None:
    assert default_output_file() == "instances_sa-east-1.json"
    assert default_output_file("us-east-1") == "instances_us-east-1.json"


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"region": "   "}, "region"),
        ({"spot_history_days": 0}, "spot_history_days"),
        ({"min_instance_count": 0}, "min_instance_count"),
        ({"max_workers": 0}, "max_workers"),
        ({"http_timeout_seconds": 0}, "http_timeout_seconds"),
        ({"http_max_retries": -1}, "http_max_retries"),
    ],
)
def test_collect_config_valida_invariantes(
    kwargs: dict[str, object], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        CollectConfig(**kwargs)  # type: ignore[arg-type]


def test_build_http_session_configura_retry_e_user_agent() -> None:
    session = build_http_session(max_retries=4, backoff_factor=0.25)
    try:
        assert session.headers["User-Agent"] == DEFAULT_USER_AGENT
        adapter = session.get_adapter("https://docs.aws.amazon.com/")
        assert isinstance(adapter, HTTPAdapter)
        assert adapter.max_retries.total == 4
        assert adapter.max_retries.backoff_factor == 0.25
        assert 503 in adapter.max_retries.status_forcelist
        assert 429 in adapter.max_retries.status_forcelist
    finally:
        session.close()
