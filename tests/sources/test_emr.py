"""Testes para emr_instances.sources.emr (unitários + contrato botocore Stubber)."""

from __future__ import annotations

from unittest.mock import MagicMock

import boto3
import pytest
from botocore.stub import Stubber

from emr_instances.errors import ReleaseNotFoundError
from emr_instances.sources import emr


def test_version_key() -> None:
    assert emr._version_key("emr-7.13.0") == (7, 13, 0)
    assert emr._version_key("emr-6.10.0") == (6, 10, 0)
    assert emr._version_key("emr-7.13.0") > emr._version_key("emr-7.12.0")
    assert emr._version_key("emr-7.13.0") > emr._version_key("emr-6.10.0")


def test_version_key_rejeita_formato_invalido() -> None:
    with pytest.raises(ValueError, match="fora do padrão GA"):
        emr._version_key("emr-8.0.0-beta")


def test_latest_release_label_ignora_prereleases_e_sufixos() -> None:
    """Sufixos como -beta, -preview e -fips nunca vencem releases GA."""
    mock_emr = MagicMock()
    mock_emr.list_release_labels.return_value = {
        "ReleaseLabels": [
            "emr-6.10.0",
            "emr-7.14.0",
            "emr-8.0.0-beta",
            "emr-7.14.0-fips",
            "emr-9.0.0-preview",
        ],
    }

    assert emr.latest_release_label(mock_emr) == "emr-7.14.0"


def test_latest_release_label_paginated() -> None:
    mock_emr = MagicMock()
    mock_emr.list_release_labels.side_effect = [
        {"ReleaseLabels": ["emr-6.10.0", "emr-7.0.0"], "NextToken": "token1"},
        {"ReleaseLabels": ["emr-7.14.0"]},
    ]

    result = emr.latest_release_label(mock_emr)
    assert result == "emr-7.14.0"
    assert mock_emr.list_release_labels.call_count == 2
    assert mock_emr.list_release_labels.call_args_list[1].kwargs == {
        "NextToken": "token1"
    }


def test_latest_release_label_vazio_levanta_erro_de_dominio() -> None:
    mock_emr = MagicMock()
    mock_emr.list_release_labels.return_value = {"ReleaseLabels": []}

    with pytest.raises(ReleaseNotFoundError, match="release label GA"):
        emr.latest_release_label(mock_emr)


def test_latest_release_label_so_betas_levanta_erro() -> None:
    mock_emr = MagicMock()
    mock_emr.list_release_labels.return_value = {
        "ReleaseLabels": ["emr-8.0.0-beta"],
    }

    with pytest.raises(ReleaseNotFoundError):
        emr.latest_release_label(mock_emr)


def test_supported_instance_types_com_paginacao_e_stubber_botocore() -> None:
    """Valida parâmetros reais das chamadas EMR usando botocore.stub.Stubber."""
    client = boto3.client("emr", region_name="sa-east-1")
    with Stubber(client) as stubber:
        stubber.add_response(
            "list_release_labels",
            {"ReleaseLabels": ["emr-7.13.0"], "NextToken": "tok-2"},
            {},
        )
        stubber.add_response(
            "list_release_labels",
            {"ReleaseLabels": ["emr-7.14.0"]},
            {"NextToken": "tok-2"},
        )
        stubber.add_response(
            "list_supported_instance_types",
            {
                "SupportedInstanceTypes": [{"Type": "m5.large", "VCPU": 2}],
                "Marker": "page2",
            },
            {"ReleaseLabel": "emr-7.14.0"},
        )
        stubber.add_response(
            "list_supported_instance_types",
            {"SupportedInstanceTypes": [{"Type": "r8gd.4xlarge", "VCPU": 16}]},
            {"ReleaseLabel": "emr-7.14.0", "Marker": "page2"},
        )

        label = emr.latest_release_label(client)
        types = emr.supported_instance_types(client, label)

    assert label == "emr-7.14.0"
    assert [t["Type"] for t in types] == ["m5.large", "r8gd.4xlarge"]
