"""Carregamento, exportação e validação do JSON Schema oficial (Draft 2020-12)."""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from emr_instances.errors import SchemaValidationError, StorageError
from emr_instances.models import Payload

__all__ = ["dump_schema", "load_schema", "schema_text", "validate_payload"]

_SCHEMA_RESOURCE = "instances.v4.schema.json"


@lru_cache(maxsize=1)
def schema_text() -> str:
    """Retorna o texto bruto UTF-8 do JSON Schema v4 embutido no pacote."""
    schema_path = resources.files("emr_instances.schemas").joinpath(_SCHEMA_RESOURCE)
    return schema_path.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def load_schema() -> dict[str, Any]:
    """Carrega o JSON Schema v4 embutido no pacote."""
    loaded: dict[str, Any] = json.loads(schema_text())
    return loaded


def dump_schema(path: str | Path) -> None:
    """Grava o JSON Schema v4 canônico em `path`."""
    target = Path(path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        text = schema_text()
        if not text.endswith("\n"):
            text += "\n"
        target.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise StorageError(f"Erro ao gravar JSON Schema em {target}: {exc}") from exc


def validate_payload(payload: Payload | dict[str, Any]) -> None:
    """Valida o payload contra o JSON Schema 2020-12 oficial.

    Levanta `SchemaValidationError` listando o caminho JSON das violações.
    """
    validator = Draft202012Validator(load_schema(), format_checker=FormatChecker())
    errors = sorted(
        validator.iter_errors(payload), key=lambda err: list(err.absolute_path)
    )
    if errors:
        formatted = []
        for err in errors[:5]:
            path = ".".join(str(part) for part in err.absolute_path) or "<root>"
            formatted.append(f"{path}: {err.message}")
        extra = f" (+{len(errors) - 5} erros)" if len(errors) > 5 else ""
        raise SchemaValidationError(
            "Payload viola o JSON Schema v4: " + "; ".join(formatted) + extra
        )
