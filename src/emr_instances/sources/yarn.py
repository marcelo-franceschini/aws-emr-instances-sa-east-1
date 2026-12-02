"""Padrões de YARN por tipo de instância, da página Task configuration do EMR.

Não existe API para isso: a memória que o YARN pode alocar por nó
(`yarn.nodemanager.resource.memory-mb`) só está publicada nessa página da
documentação, numa tabela por tipo. Usa a versão em Markdown da página, que é
bem mais estável de ler que o HTML.
"""

from __future__ import annotations

import logging
import math
import re

import requests

from emr_instances.config import HTTP_TIMEOUT_SECONDS
from emr_instances.errors import SourceFetchError, SourceFormatError
from emr_instances.http import build_http_session
from emr_instances.models import YarnDefaults

__all__ = ["YARN_DOC_URL", "parse_yarn_defaults", "yarn_defaults"]

logger = logging.getLogger(__name__)

YARN_DOC_URL = (
    "https://docs.aws.amazon.com/emr/latest/ReleaseGuide/emr-hadoop-task-config.md"
)

# Cada tabela é precedida por uma linha só com o tipo em negrito: **c5.xlarge**
_TYPE_LINE = re.compile(r"^\*\*([a-z0-9][a-z0-9-]*\.[a-z0-9-]+)\*\*\s*$")
# Cabeçalho da tabela, com o nome da primeira coluna de valor
_HEADER = re.compile(r"^\|\s*Configuration option\s*\|\s*([^|]*?)\s*\|")
# Linha de tabela com a propriedade e o valor da primeira coluna de valor
_ROW = re.compile(r"^\|\s*(yarn\.[\w.-]+)\s*\|\s*([^|]*?)\s*\|")

_DEFAULT_COLUMN = "Default value"
_NODEMANAGER = "yarn.nodemanager.resource.memory-mb"
_MAX_ALLOCATION = "yarn.scheduler.maximum-allocation-mb"
_MIN_ALLOCATION = "yarn.scheduler.minimum-allocation-mb"
_USED = (_NODEMANAGER, _MAX_ALLOCATION, _MIN_ALLOCATION)


def parse_yarn_defaults(markdown: str) -> dict[str, YarnDefaults]:
    """Extrai {instance_type: YarnDefaults} do Markdown da página.

    Só a coluna de valor padrão é lida; a coluna "com HBase" é ignorada. Um tipo
    sem a linha do NodeManager é descartado. Qualquer desvio estrutural levanta
    `SourceFormatError`.
    """
    defaults: dict[str, YarnDefaults] = {}
    current: str | None = None
    values: dict[str, int] = {}

    def close() -> None:
        if current is not None and _NODEMANAGER in values:
            defaults[current] = {
                "nodemanager_memory_mb": values[_NODEMANAGER],
                "scheduler_max_allocation_mb": values.get(_MAX_ALLOCATION),
                "scheduler_min_allocation_mb": values.get(_MIN_ALLOCATION),
            }

    for line in markdown.splitlines():
        type_match = _TYPE_LINE.match(line)
        if type_match:
            close()
            current, values = type_match.group(1), {}
            continue
        if line.startswith("#"):
            # seção nova: tabela que vier antes do próximo tipo não é do anterior
            close()
            current, values = None, {}
            continue
        if current is None:
            continue
        header_match = _HEADER.match(line)
        if header_match and header_match.group(1) != _DEFAULT_COLUMN:
            raise SourceFormatError(
                f"Tabela de YARN de {current} com a coluna "
                f"{header_match.group(1)!r} no lugar de {_DEFAULT_COLUMN!r}"
            )
        row_match = _ROW.match(line)
        if row_match and row_match.group(1) in _USED:
            name, value = row_match.groups()
            values[name] = _megabytes(current, name, value)
    close()
    return defaults


def _megabytes(instance_type: str, name: str, value: str) -> int:
    """Valor da coluna padrão em MB inteiros estritamente positivos.

    A página usa inteiros e, em pelo menos um tipo (is4gen.xlarge, `17572.12`),
    decimal; os dois valem. Valores não finitos, zero ou negativos indicam
    mudança ou corrupção de formato.
    """
    try:
        parsed = float(value)
    except ValueError:
        raise SourceFormatError(
            f"{name} de {instance_type} não é número: {value!r}"
        ) from None
    if not math.isfinite(parsed) or parsed <= 0:
        raise SourceFormatError(
            f"{name} de {instance_type} deve ser positivo e finito: {value!r}"
        )
    return round(parsed)


def yarn_defaults(
    *,
    session: requests.Session | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> dict[str, YarnDefaults]:
    """Baixa a página e devolve os padrões de YARN por tipo de instância.

    Usa sessão HTTP com retry exponencial. Erro de rede/HTTP levanta
    `SourceFetchError`; página sem nenhuma tabela reconhecida levanta
    `SourceFormatError`.
    """
    owns_session = session is None
    http = session or build_http_session()
    try:
        response = http.get(YARN_DOC_URL, timeout=timeout)
        response.raise_for_status()
    except requests.RequestException as exc:
        raise SourceFetchError(
            f"Erro ao buscar a página Task configuration do EMR ({YARN_DOC_URL}): {exc}"
        ) from exc
    finally:
        if owns_session:
            http.close()

    defaults = parse_yarn_defaults(response.text)
    if not defaults:
        raise SourceFormatError(
            "A página Task configuration foi baixada, mas nenhuma tabela foi "
            "reconhecida: o formato da documentação provavelmente mudou."
        )
    return defaults
