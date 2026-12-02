"""Criação dos clients boto3 usados pela coleta."""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

import boto3
from botocore.config import Config

from emr_instances.config import CollectConfig

if TYPE_CHECKING:
    from mypy_boto3_ec2 import EC2Client
    from mypy_boto3_emr import EMRClient
    from mypy_boto3_pricing import PricingClient

__all__ = ["AwsClients", "build_clients"]

_BOTO_MAX_ATTEMPTS = 5
_BOTO_MAX_POOL_CONNECTIONS = 16


class AwsClients(NamedTuple):
    """Clients boto3 usados pela coleta (compatível com desempacotamento em tupla)."""

    emr: EMRClient
    ec2: EC2Client
    pricing: PricingClient


def build_clients(config: CollectConfig | None = None) -> AwsClients:
    """Cria clients boto3 com retry adaptativo e pool dimensionado para concorrência."""
    cfg = config or CollectConfig()
    client_config = Config(
        retries={"max_attempts": _BOTO_MAX_ATTEMPTS, "mode": "adaptive"},
        max_pool_connections=_BOTO_MAX_POOL_CONNECTIONS,
    )
    session = boto3.Session()
    emr = session.client("emr", region_name=cfg.region, config=client_config)
    ec2 = session.client("ec2", region_name=cfg.region, config=client_config)
    pricing = session.client(
        "pricing",
        region_name=cfg.pricing_endpoint_region,
        config=client_config,
    )
    return AwsClients(emr=emr, ec2=ec2, pricing=pricing)
