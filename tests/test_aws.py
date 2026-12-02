"""Testes para emr_instances.aws."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from emr_instances.aws import AwsClients, build_clients
from emr_instances.config import CollectConfig


def test_build_clients_usa_regioes_e_pool_configurados() -> None:
    """Cria clients emr/ec2 na região alvo e pricing em us-east-1 com pool >= 16."""
    mock_session = MagicMock()
    emr_c, ec2_c, pricing_c = MagicMock(), MagicMock(), MagicMock()
    mock_session.client.side_effect = [emr_c, ec2_c, pricing_c]

    cfg = CollectConfig(region="us-east-1", pricing_endpoint_region="us-east-1")
    with patch("emr_instances.aws.boto3.Session", return_value=mock_session):
        clients = build_clients(cfg)

    assert isinstance(clients, AwsClients)
    emr, ec2, pricing = clients
    assert (emr, ec2, pricing) == (emr_c, ec2_c, pricing_c)

    calls = mock_session.client.call_args_list
    assert calls[0].args == ("emr",)
    assert calls[0].kwargs["region_name"] == "us-east-1"
    assert calls[1].args == ("ec2",)
    assert calls[1].kwargs["region_name"] == "us-east-1"
    assert calls[2].args == ("pricing",)
    assert calls[2].kwargs["region_name"] == "us-east-1"

    boto_cfg = calls[0].kwargs["config"]
    assert boto_cfg.retries == {"max_attempts": 5, "mode": "adaptive"}
    assert boto_cfg.max_pool_connections == 16


def test_build_clients_padrao_sa_east_1() -> None:
    """Sem argumento explícito, usa sa-east-1 e pricing em us-east-1."""
    mock_session = MagicMock()
    mock_session.client.side_effect = [MagicMock(), MagicMock(), MagicMock()]

    with patch("emr_instances.aws.boto3.Session", return_value=mock_session):
        build_clients()

    calls = mock_session.client.call_args_list
    assert calls[0].kwargs["region_name"] == "sa-east-1"
    assert calls[1].kwargs["region_name"] == "sa-east-1"
    assert calls[2].kwargs["region_name"] == "us-east-1"
