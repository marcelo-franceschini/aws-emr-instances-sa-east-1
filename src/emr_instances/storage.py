"""Persistência atômica e leitura de snapshots JSON e resumos em disco."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from emr_instances.errors import StorageError
from emr_instances.models import Payload

__all__ = [
    "read_payload",
    "write_output",
    "write_summary_markdown",
]

logger = logging.getLogger(__name__)


def read_payload(path: str | Path) -> dict[str, Any]:
    """Lê um arquivo JSON de snapshot existente."""
    target = Path(path)
    try:
        loaded: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
        return loaded
    except (OSError, ValueError) as exc:
        raise StorageError(f"Erro ao ler {target}: {exc}") from exc


def write_output(payload: Payload, path: str | Path) -> None:
    """Escreve o payload como JSON UTF-8 indentado de forma atômica.

    Grava primeiro em arquivo temporário no mesmo diretório e finaliza com
    `os.replace`, evitando arquivos corrompidos ou truncados em caso de falha.
    """
    target = Path(path)
    parent = target.parent
    tmp_path: Path | None = None
    try:
        parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            json.dump(payload, tmp, indent=2, ensure_ascii=False)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        logger.info("Salvo em %s", target)
    except OSError as exc:
        raise StorageError(f"Erro ao escrever {target}: {exc}") from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                logger.warning("Não foi possível remover temporário %s", tmp_path)


def write_summary_markdown(markdown: str, path: str | Path) -> None:
    """Anexa o resumo Markdown em arquivo (compatível com `$GITHUB_STEP_SUMMARY`)."""
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as handle:
            handle.write(markdown)
            if not markdown.endswith("\n"):
                handle.write("\n")
    except OSError as exc:
        raise StorageError(f"Erro ao escrever resumo em {target}: {exc}") from exc
