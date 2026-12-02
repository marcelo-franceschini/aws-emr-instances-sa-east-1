"""Testes para emr_instances.sources.yarn."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import requests

from emr_instances.errors import SourceFetchError, SourceFormatError
from emr_instances.sources import yarn

DOC_FIXTURE = """# Task configuration

Texto introdutório que menciona yarn.nodemanager.resource.memory-mb sem tabela.

### c5 instances
<a name="emr-hadoop-task-config-c5"></a>


**c5.xlarge**

| Configuration option | Default value | With HBase installed |
| --- | --- | --- |
| mapreduce.map.java.opts | -Xmx1229m | -Xmx1229m |
| yarn.scheduler.minimum-allocation-mb | 1 | 1 |
| yarn.scheduler.maximum-allocation-mb | 6144 | 3072 |
| yarn.nodemanager.resource.memory-mb | 6144 | 3072 |


**c7i-flex.large**

| Configuration option | Default value | With HBase installed |
| --- | --- | --- |
| yarn.nodemanager.resource.memory-mb | 3072 | 1536 |


**m5.large**

| Configuration option | Default value | With HBase installed |
| --- | --- | --- |
| mapreduce.map.memory.mb | 1536 | 1536 |
"""


def _tabela(tipo: str, *linhas: str, cabecalho: str | None = None) -> str:
    cabecalho = (
        cabecalho or "| Configuration option | Default value | With HBase installed |"
    )
    return "\n".join([f"**{tipo}**", "", cabecalho, "| --- | --- | --- |", *linhas])


def test_parse_yarn_defaults_basico() -> None:
    result = yarn.parse_yarn_defaults(DOC_FIXTURE)
    assert result["c5.xlarge"] == {
        "nodemanager_memory_mb": 6144,
        "scheduler_max_allocation_mb": 6144,
        "scheduler_min_allocation_mb": 1,
    }
    assert result["c7i-flex.large"] == {
        "nodemanager_memory_mb": 3072,
        "scheduler_max_allocation_mb": None,
        "scheduler_min_allocation_mb": None,
    }
    assert "m5.large" not in result


def test_parse_aceita_decimal_e_rejeita_valores_invalidos() -> None:
    decimal_doc = _tabela(
        "is4gen.xlarge",
        "| yarn.nodemanager.resource.memory-mb | 17572.12 | 8786.06 |",
    )
    assert (
        yarn.parse_yarn_defaults(decimal_doc)["is4gen.xlarge"]["nodemanager_memory_mb"]
        == 17572
    )

    for bad_value in ("6,144", "0", "-1024", "nan", "inf"):
        bad_doc = _tabela(
            "c5.xlarge",
            f"| yarn.nodemanager.resource.memory-mb | {bad_value} | 1024 |",
        )
        with pytest.raises(SourceFormatError):
            yarn.parse_yarn_defaults(bad_doc)


def test_parse_colunas_trocadas_e_heading_isolamento() -> None:
    swapped = _tabela(
        "c5.xlarge",
        "| yarn.nodemanager.resource.memory-mb | 3072 | 6144 |",
        cabecalho="| Configuration option | With HBase installed | Default value |",
    )
    with pytest.raises(SourceFormatError, match=r"c5\.xlarge"):
        yarn.parse_yarn_defaults(swapped)

    isolated = "\n".join(
        [
            _tabela(
                "c5.xlarge", "| yarn.nodemanager.resource.memory-mb | 6144 | 3072 |"
            ),
            "### Outra seção",
            "| Configuration option | Default value | With HBase installed |",
            "| --- | --- | --- |",
            "| yarn.nodemanager.resource.memory-mb | 999 | 999 |",
        ]
    )
    assert (
        yarn.parse_yarn_defaults(isolated)["c5.xlarge"]["nodemanager_memory_mb"] == 6144
    )


def test_yarn_defaults_sucesso_rede_e_formato() -> None:
    session = MagicMock(spec=requests.Session)
    resp = MagicMock()
    resp.text = DOC_FIXTURE
    session.get.return_value = resp

    result = yarn.yarn_defaults(session=session)
    assert result["c5.xlarge"]["nodemanager_memory_mb"] == 6144
    assert session.get.call_args.args[0] == yarn.YARN_DOC_URL

    # Erro HTTP/rede -> SourceFetchError
    session.get.side_effect = requests.Timeout("timeout")
    with pytest.raises(SourceFetchError, match="Task configuration"):
        yarn.yarn_defaults(session=session)

    # Página sem tabelas -> SourceFormatError
    session.get.side_effect = None
    resp.text = "# Documentação reescrita"
    with pytest.raises(SourceFormatError, match="formato"):
        yarn.yarn_defaults(session=session)
