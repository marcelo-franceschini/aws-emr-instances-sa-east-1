"""Sessão HTTP compartilhada com retry exponencial para fontes públicas."""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from emr_instances.config import HTTP_MAX_RETRIES

__all__ = ["DEFAULT_USER_AGENT", "build_http_session"]

DEFAULT_USER_AGENT = "aws-emr-instances-collector/0.2 (+https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1)"

_RETRY_STATUS_CODES = (429, 500, 502, 503, 504)


def build_http_session(
    *,
    max_retries: int = HTTP_MAX_RETRIES,
    backoff_factor: float = 0.5,
    user_agent: str = DEFAULT_USER_AGENT,
) -> requests.Session:
    """Cria uma `requests.Session` com retry exponencial e User-Agent explícito."""
    session = requests.Session()
    session.headers.update({"User-Agent": user_agent})

    retry = Retry(
        total=max_retries,
        connect=max_retries,
        read=max_retries,
        status=max_retries,
        backoff_factor=backoff_factor,
        status_forcelist=_RETRY_STATUS_CODES,
        allowed_methods=frozenset({"GET", "HEAD"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session
