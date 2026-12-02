"""Instâncias suportadas pelo EMR (ListReleaseLabels / ListSupportedInstanceTypes)."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TYPE_CHECKING

from emr_instances.errors import ReleaseNotFoundError

if TYPE_CHECKING:
    from mypy_boto3_emr import EMRClient
    from mypy_boto3_emr.type_defs import SupportedInstanceTypeTypeDef

__all__ = ["latest_release_label", "supported_instance_types"]

# Apenas releases GA estáveis (ex.: emr-7.14.0), excluindo sufixos como
# -beta, -preview ou -fips na seleção automática.
_GA_RELEASE_RE = re.compile(r"^emr-(\d+)\.(\d+)\.(\d+)$")


def _paginate_token[T](
    fetch_page: Callable[[str | None], tuple[list[T], str | None]],
) -> list[T]:
    """Itera páginas baseadas em cursor (`NextToken` ou `Marker`) até o fim."""
    items: list[T] = []
    token: str | None = None
    while True:
        page_items, token = fetch_page(token)
        items.extend(page_items)
        if not token:
            break
    return items


def latest_release_label(emr: EMRClient) -> str:
    """Retorna o release label GA mais recente do EMR disponível na região.

    `emr:ListReleaseLabels` pagina via `NextToken` (diferente de
    `ListSupportedInstanceTypes`, que usa `Marker`).
    """

    def fetch(next_token: str | None) -> tuple[list[str], str | None]:
        response = (
            emr.list_release_labels(NextToken=next_token)
            if next_token
            else emr.list_release_labels()
        )
        return list(response.get("ReleaseLabels", [])), response.get("NextToken")

    labels = _paginate_token(fetch)
    ga_labels = [label for label in labels if _GA_RELEASE_RE.match(label)]
    if not ga_labels:
        raise ReleaseNotFoundError(
            "Nenhum release label GA válido do EMR (ex.: emr-7.x.y) foi "
            f"encontrado na região (recebidos: {len(labels)})"
        )
    return max(ga_labels, key=_version_key)


def _version_key(label: str) -> tuple[int, int, int]:
    """Chave numérica (major, minor, patch) para comparação de releases GA."""
    match = _GA_RELEASE_RE.match(label)
    if match is None:
        raise ValueError(f"Release label fora do padrão GA: {label!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def supported_instance_types(
    emr: EMRClient, release_label: str
) -> list[SupportedInstanceTypeTypeDef]:
    """Retorna todos os tipos de instância suportados para um release label."""

    def fetch(
        marker: str | None,
    ) -> tuple[list[SupportedInstanceTypeTypeDef], str | None]:
        response = (
            emr.list_supported_instance_types(ReleaseLabel=release_label, Marker=marker)
            if marker
            else emr.list_supported_instance_types(ReleaseLabel=release_label)
        )
        return (
            list(response.get("SupportedInstanceTypes", [])),
            response.get("Marker"),
        )

    return _paginate_token(fetch)
