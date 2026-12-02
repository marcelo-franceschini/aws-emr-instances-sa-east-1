"""Configuração compartilhada e objeto imutável de execução (`CollectConfig`).

Endpoints de serviços de terceiros moram no módulo que fala com cada serviço;
aqui ficam os padrões transversais e o dataclass imutável injetado na coleta.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "MAX_MISSING_CATALOG_RATIO",
    "MAX_MISSING_PRICE_RATIO",
    "MAX_MISSING_PUBLIC_DATA_RATIO",
    "MAX_WORKERS",
    "MIN_INSTANCE_COUNT",
    "OUTPUT_FILE",
    "PRICING_ENDPOINT_REGION",
    "REGION",
    "SPOT_HISTORY_DAYS",
    "CollectConfig",
    "default_output_file",
]

REGION = "sa-east-1"
PRICING_ENDPOINT_REGION = "us-east-1"

OUTPUT_FILE = f"instances_{REGION}.json"

MAX_MISSING_PRICE_RATIO = 0.05  # 5% de preços faltando é limite de erro
MAX_MISSING_CATALOG_RATIO = 0.05  # 5% de catálogo/hardware/AZs faltando
MAX_MISSING_PUBLIC_DATA_RATIO = 0.25  # 25% de folga para fontes públicas fora de API
MIN_INSTANCE_COUNT = 1  # nunca aprovar coleta vazia

# Janela do histórico de preço spot usada nas estatísticas por AZ. A API guarda
# até 90 dias; 30 cobre o ciclo mensal sem puxar o histórico inteiro.
SPOT_HISTORY_DAYS = 30

# Paralelismo padrão na coleta das fontes independentes (I/O-bound).
MAX_WORKERS = 6

HTTP_TIMEOUT_SECONDS = 30.0
HTTP_MAX_RETRIES = 3


def default_output_file(region: str = REGION) -> str:
    """Nome padrão do JSON de saída para uma região AWS."""
    return f"instances_{region}.json"


@dataclass(frozen=True, slots=True)
class CollectConfig:
    """Parâmetros imutáveis de uma execução da coleta.

    Centralizar a configuração aqui elimina o acoplamento global a constantes de
    módulo e torna a coleta parametrizável por região, janela spot e limites.
    """

    region: str = REGION
    pricing_endpoint_region: str = PRICING_ENDPOINT_REGION
    spot_history_days: int = SPOT_HISTORY_DAYS
    max_missing_price_ratio: float = MAX_MISSING_PRICE_RATIO
    max_missing_catalog_ratio: float = MAX_MISSING_CATALOG_RATIO
    max_missing_public_data_ratio: float = MAX_MISSING_PUBLIC_DATA_RATIO
    min_instance_count: int = MIN_INSTANCE_COUNT
    max_workers: int = MAX_WORKERS
    http_timeout_seconds: float = HTTP_TIMEOUT_SECONDS
    http_max_retries: int = HTTP_MAX_RETRIES

    def __post_init__(self) -> None:
        if not self.region.strip():
            raise ValueError("region não pode ser vazia")
        if self.spot_history_days <= 0:
            raise ValueError("spot_history_days deve ser positivo")
        if self.min_instance_count < 1:
            raise ValueError("min_instance_count deve ser pelo menos 1")
        if self.max_workers < 1:
            raise ValueError("max_workers deve ser pelo menos 1")
        if self.http_timeout_seconds <= 0:
            raise ValueError("http_timeout_seconds deve ser positivo")
        if self.http_max_retries < 0:
            raise ValueError("http_max_retries não pode ser negativo")
