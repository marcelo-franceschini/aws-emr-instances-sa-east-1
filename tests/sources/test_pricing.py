"""Testes para emr_instances.sources.pricing (unitários + contrato botocore Stubber)."""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.stub import Stubber

from emr_instances.sources import pricing


def _product(
    instance_type: str,
    usd: str,
    *,
    unit: str = "Hrs",
    **attrs: str,
) -> dict[str, Any]:
    return {
        "product": {
            "attributes": {
                "instanceType": instance_type,
                "locationType": "AWS Region",
                "physicalProcessor": "AWS Graviton4 Processor",
                "instanceFamily": "Memory optimized",
                "normalizationSizeFactor": "32",
                **attrs,
            }
        },
        "terms": {
            "OnDemand": {
                "sku.TERM1": {
                    "priceDimensions": {
                        "dim1": {"unit": unit, "pricePerUnit": {"USD": usd}}
                    }
                }
            }
        },
    }


def _emr_product(
    instance_type: str, usd: str, *, unit: str = "Hrs", **attrs: str
) -> dict[str, Any]:
    attributes = {
        "instanceType": instance_type,
        "softwareType": "EMR",
        "locationType": "AWS Region",
        **attrs,
    }
    return {
        "product": {"attributes": attributes},
        "terms": {
            "OnDemand": {
                "sku.TERM1": {
                    "priceDimensions": {
                        "dim1": {"unit": unit, "pricePerUnit": {"USD": usd}}
                    }
                }
            }
        },
    }


def _pricing_with(products: list[dict[str, Any]]) -> tuple[MagicMock, MagicMock]:
    mock_pricing = MagicMock()
    paginator = MagicMock()
    mock_pricing.get_paginator.return_value = paginator
    paginator.paginate.return_value = [
        {"PriceList": [json.dumps(product) for product in products]}
    ]
    return mock_pricing, paginator


def test_on_demand_prices_usa_filtros_endurecidos_e_regiao_parametrizada() -> None:
    mock_pricing, paginator = _pricing_with([_product("r8gd.4xlarge", "1.8616")])

    result = pricing.on_demand_prices(mock_pricing, region="us-east-1")

    assert result["r8gd.4xlarge"]["usd_hour"] == 1.8616
    kwargs = paginator.paginate.call_args.kwargs
    assert kwargs["ServiceCode"] == "AmazonEC2"
    filters = {(f["Field"], f["Value"]) for f in kwargs["Filters"]}
    assert ("regionCode", "us-east-1") in filters
    assert ("locationType", "AWS Region") in filters
    assert ("marketoption", "OnDemand") in filters
    assert ("licenseModel", "No License required") in filters
    assert ("operation", "RunInstances") in filters


def test_on_demand_prices_ignora_preco_zero_local_zone_e_unidade_errada() -> None:
    mock_pricing, _ = _pricing_with(
        [
            _product("m5.large", "0.096"),
            _product("m5.large", "0.000000"),
            _product("m5.large", "0.150", locationType="AWS Local Zone"),
            _product("m5.large", "0.200", unit="Quantity"),
            _product("c5.large", "0.0"),
        ]
    )

    result = pricing.on_demand_prices(mock_pricing)
    assert list(result) == ["m5.large"]
    assert result["m5.large"]["usd_hour"] == 0.096


def test_on_demand_prices_conflito_rejeita_em_vez_de_sobrescrever(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_pricing, _ = _pricing_with(
        [
            _product("m5.large", "0.096"),
            _product("m5.large", "0.120"),
            _product("c5.large", "0.085"),
        ]
    )

    with caplog.at_level(logging.WARNING):
        result = pricing.on_demand_prices(mock_pricing)

    assert set(result) == {"c5.large"}
    assert "m5.large" in caplog.text


def test_parse_normalization_factor() -> None:
    assert pricing._parse_normalization_factor("32") == 32
    assert isinstance(pricing._parse_normalization_factor("32"), int)
    assert pricing._parse_normalization_factor("0.25") == 0.25
    assert pricing._parse_normalization_factor("NA") is None
    assert pricing._parse_normalization_factor(None) is None


def test_emr_fees_filtra_software_unidade_e_conflitos(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mock_pricing, _ = _pricing_with(
        [
            _emr_product("m5.xlarge", "0.048"),
            _emr_product("m5.xlarge", "0.048"),  # repetido igual: ok
            _emr_product("m5.xlarge", "0.200", softwareType="MapR-M5"),
            _emr_product("c5.xlarge", "0.04"),
            _emr_product("c5.xlarge", "0.06"),  # conflito
            _emr_product("r5.xlarge", "0.0"),
        ]
    )

    with caplog.at_level(logging.WARNING):
        result = pricing.emr_fees(mock_pricing)

    assert result == {"m5.xlarge": 0.048}
    assert "c5.xlarge" in caplog.text


def test_ebs_gp3_price_unico_ambiguo_e_ausente(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gp3 = {
        "product": {"attributes": {"volumeApiName": "gp3"}},
        "terms": {
            "OnDemand": {
                "t1": {
                    "priceDimensions": {
                        "d1": {"unit": "GB-Mo", "pricePerUnit": {"USD": "0.152"}}
                    }
                }
            }
        },
    }
    mock_pricing, _ = _pricing_with([gp3])
    assert pricing.ebs_gp3_price(mock_pricing) == 0.152

    gp3_alt = {
        "product": {"attributes": {"volumeApiName": "gp3"}},
        "terms": {
            "OnDemand": {
                "t1": {
                    "priceDimensions": {
                        "d1": {"unit": "GB-Mo", "pricePerUnit": {"USD": "0.199"}}
                    }
                }
            }
        },
    }
    mock_ambig, _ = _pricing_with([gp3, gp3_alt])
    with caplog.at_level(logging.WARNING):
        assert pricing.ebs_gp3_price(mock_ambig) is None
    assert "ambíguo" in caplog.text

    mock_empty, _ = _pricing_with([])
    assert pricing.ebs_gp3_price(mock_empty) is None


def test_pricing_contrato_botocore_stubber() -> None:
    """Valida parâmetros de GetProducts usando botocore.stub.Stubber."""
    client = boto3.client("pricing", region_name="us-east-1")
    with Stubber(client) as stubber:
        stubber.add_response(
            "get_products",
            {"PriceList": [json.dumps(_product("r8gd.4xlarge", "1.8616"))]},
            {
                "ServiceCode": "AmazonEC2",
                "Filters": [
                    {"Type": "TERM_MATCH", "Field": "regionCode", "Value": "sa-east-1"},
                    {
                        "Type": "TERM_MATCH",
                        "Field": "locationType",
                        "Value": "AWS Region",
                    },
                    {
                        "Type": "TERM_MATCH",
                        "Field": "operatingSystem",
                        "Value": "Linux",
                    },
                    {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
                    {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
                    {"Type": "TERM_MATCH", "Field": "capacitystatus", "Value": "Used"},
                    {
                        "Type": "TERM_MATCH",
                        "Field": "licenseModel",
                        "Value": "No License required",
                    },
                    {
                        "Type": "TERM_MATCH",
                        "Field": "marketoption",
                        "Value": "OnDemand",
                    },
                    {
                        "Type": "TERM_MATCH",
                        "Field": "operation",
                        "Value": "RunInstances",
                    },
                ],
            },
        )
        result = pricing.on_demand_prices(client, region="sa-east-1")

    assert result["r8gd.4xlarge"]["usd_hour"] == 1.8616
