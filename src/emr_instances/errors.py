"""Exceções de domínio do projeto.

As camadas internas (coleta, validação, schema, storage) levantam estes erros;
só a camada `cli/` os traduz em código de saída. Isso mantém os módulos
reutilizáveis e testáveis sem precisar capturar `SystemExit`.
"""

from __future__ import annotations

__all__ = [
    "CoverageError",
    "EmrInstancesError",
    "ReleaseNotFoundError",
    "SchemaValidationError",
    "SourceFetchError",
    "SourceFormatError",
    "StorageError",
]


class EmrInstancesError(Exception):
    """Base de todos os erros previstos do projeto."""


class ReleaseNotFoundError(EmrInstancesError):
    """Nenhum release GA válido do EMR foi encontrado na região."""


class CoverageError(EmrInstancesError):
    """A cobertura dos dados coletados ficou abaixo do mínimo aceitável."""

    def __init__(self, message: str, *, violations: tuple[str, ...] = ()) -> None:
        super().__init__(message)
        self.violations = violations


class StorageError(EmrInstancesError):
    """Falha ao ler ou gravar arquivos JSON em disco."""


class SourceFetchError(EmrInstancesError):
    """Falha de rede ou HTTP ao consultar uma fonte pública externa."""


class SourceFormatError(EmrInstancesError):
    """Uma fonte de fora das APIs mudou de formato e o parser não a reconhece.

    Existe para a coleta falhar alto em vez de publicar valores errados ou nulos.
    """


class SchemaValidationError(EmrInstancesError):
    """O payload gerado viola o JSON Schema oficial do catálogo."""
