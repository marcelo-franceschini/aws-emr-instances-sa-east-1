"""Preços via Price List API (pricing:GetProducts, endpoint us-east-1).

Três ofertas:
- EC2 on-demand Linux (com atributos de catálogo);
- Taxa do EMR por instância-hora;
- Preço de referência de armazenamento EBS gp3 (USD/GB-mês) para comparação
  de custo de shuffle entre instâncias EBS-only e instâncias com NVMe local.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from emr_instances.config import REGION
from emr_instances.models import PricingProduct

if TYPE_CHECKING:
    from mypy_boto3_pricing import PricingClient

__all__ = ["ebs_gp3_price", "emr_fees", "on_demand_prices"]

logger = logging.getLogger(__name__)


def on_demand_prices(
    pricing: PricingClient, region: str = REGION
) -> dict[str, PricingProduct]:
    """Mapeia {instance_type: PricingProduct} para a região inteira.

    Endurece os filtros da Price List (`locationType=AWS Region`,
    `marketoption=OnDemand`, `licenseModel=No License required`,
    `operation=RunInstances`), ignora SKUs com preço <= 0 ou unidade != Hrs e
    rejeita tipos com múltiplos preços conflitantes em vez de aplicar
    last-write-wins silencioso.
    """
    candidates: dict[str, dict[float, PricingProduct]] = {}
    paginator = pricing.get_paginator("get_products")
    pages = paginator.paginate(
        ServiceCode="AmazonEC2",
        Filters=[
            {"Type": "TERM_MATCH", "Field": "regionCode", "Value": region},
            {"Type": "TERM_MATCH", "Field": "locationType", "Value": "AWS Region"},
            {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
            {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
            {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
            {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": "Used"},
            {
                "Type": "TERM_MATCH",
                "Field": "licenseModel",
                "Value": "No License required",
            },
            {"Type": "TERM_MATCH", "Field": "marketoption", "Value": "OnDemand"},
            {"Type": "TERM_MATCH", "Field": "operation", "Value": "RunInstances"},
        ],
    )
    for page in pages:
        for raw in page["PriceList"]:
            product = json.loads(raw)
            attrs = product.get("product", {}).get("attributes", {})
            instance_type = attrs.get("instanceType")
            location_type = attrs.get("locationType")
            if location_type is not None and location_type != "AWS Region":
                continue
            price = _extract_on_demand_usd(product, expected_unit="Hrs")
            if not instance_type or price is None or price <= 0:
                continue
            item: PricingProduct = {
                "usd_hour": price,
                "processor_name": attrs.get("physicalProcessor"),
                "family_category": attrs.get("instanceFamily"),
                "normalization_factor": _parse_normalization_factor(
                    attrs.get("normalizationSizeFactor")
                ),
            }
            candidates.setdefault(instance_type, {})[price] = item

    prices: dict[str, PricingProduct] = {}
    for instance_type, by_price in candidates.items():
        if len(by_price) == 1:
            prices[instance_type] = next(iter(by_price.values()))
        else:
            logger.warning(
                "Preço on-demand ambíguo para %s: %s; ignorado",
                instance_type,
                sorted(by_price),
            )
    return prices


def emr_fees(pricing: PricingClient, region: str = REGION) -> dict[str, float]:
    """Mapeia {instance_type: taxa do EMR em USD/hora} para a região inteira.

    Só o produto com `softwareType` "EMR", preço positivo e unidade "Hrs" entra.
    Se houver mais de um preço distinto para o mesmo tipo, o conflito é logado
    e o tipo fica fora.
    """
    candidates: dict[str, set[float]] = {}
    paginator = pricing.get_paginator("get_products")
    pages = paginator.paginate(
        ServiceCode="ElasticMapReduce",
        Filters=[{"Type": "TERM_MATCH", "Field": "regionCode", "Value": region}],
    )
    for page in pages:
        for raw in page["PriceList"]:
            product = json.loads(raw)
            attrs = product.get("product", {}).get("attributes", {})
            instance_type = attrs.get("instanceType")
            software = attrs.get("softwareType")
            location_type = attrs.get("locationType")
            if location_type is not None and location_type != "AWS Region":
                continue
            price = _extract_on_demand_usd(product, expected_unit="Hrs")
            if not instance_type or price is None or price <= 0:
                continue
            if software != "EMR":
                continue
            candidates.setdefault(instance_type, set()).add(price)

    fees: dict[str, float] = {}
    for instance_type, prices in candidates.items():
        if len(prices) == 1:
            fees[instance_type] = next(iter(prices))
        else:
            logger.warning(
                "Taxa do EMR ambígua para %s: %s; ignorada",
                instance_type,
                sorted(prices),
            )
    return fees


def ebs_gp3_price(pricing: PricingClient, region: str = REGION) -> float | None:
    """Preço de referência do EBS gp3 na região (USD por GB-mês), ou None."""
    prices: set[float] = set()
    paginator = pricing.get_paginator("get_products")
    pages = paginator.paginate(
        ServiceCode="AmazonEC2",
        Filters=[
            {"Type": "TERM_MATCH", "Field": "regionCode", "Value": region},
            {"Type": "TERM_MATCH", "Field": "locationType", "Value": "AWS Region"},
            {"Type": "TERM_MATCH", "Field": "productFamily", "Value": "Storage"},
            {"Type": "TERM_MATCH", "Field": "volumeApiName", "Value": "gp3"},
        ],
    )
    for page in pages:
        for raw in page["PriceList"]:
            product = json.loads(raw)
            price = _extract_on_demand_usd(product, expected_unit="GB-Mo")
            if price is not None and price > 0:
                prices.add(price)

    if len(prices) == 1:
        return next(iter(prices))
    if len(prices) > 1:
        logger.warning(
            "Preço EBS gp3 ambíguo em %s: %s; ignorado", region, sorted(prices)
        )
    return None


def _extract_on_demand_usd(
    product: dict[str, Any], *, expected_unit: str | None = None
) -> float | None:
    """Extrai o preço USD positivo dos termos OnDemand de um produto.

    Quando `expected_unit` é fornecido (ex.: "Hrs", "GB-Mo"), ignora dimensões
    cuja unidade declarada seja diferente; dimensões sem campo `unit` continuam
    aceitas para compatibilidade com payloads enxutos.
    """
    on_demand = product.get("terms", {}).get("OnDemand", {})
    found: set[float] = set()
    for term in on_demand.values():
        for dimension in term.get("priceDimensions", {}).values():
            unit = dimension.get("unit")
            if expected_unit is not None and unit is not None and unit != expected_unit:
                continue
            usd = dimension.get("pricePerUnit", {}).get("USD")
            if usd is None:
                continue
            try:
                value = round(float(usd), 6)
            except (TypeError, ValueError):
                continue
            if value > 0:
                found.add(value)
    if len(found) == 1:
        return next(iter(found))
    return None


def _parse_normalization_factor(value: str | None) -> float | None:
    """Converte o fator de normalização, que a API entrega como string.

    Devolve int quando o valor é inteiro para o JSON sair `32` em vez de `32.0`;
    os tamanhos menores são fracionários (`0.25`, `0.5`) e continuam float.
    Valores não numéricos (a API usa "NA" em alguns produtos) viram None.
    """
    if value is None:
        return None
    try:
        factor = float(value)
    except ValueError:
        return None
    return int(factor) if factor.is_integer() else factor
