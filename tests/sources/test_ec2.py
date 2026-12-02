"""Testes para emr_instances.sources.ec2 (unitários + contrato botocore Stubber)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import boto3
import pytest
from botocore.exceptions import ClientError
from botocore.stub import Stubber

from emr_instances.sources import ec2


def _instance_info(**overrides: Any) -> dict[str, Any]:
    """InstanceTypeInfo completo (r8gd.4xlarge), com sobrescrita por chave."""
    info: dict[str, Any] = {
        "InstanceType": "r8gd.4xlarge",
        "CurrentGeneration": True,
        "BareMetal": False,
        "Hypervisor": "nitro",
        "BurstablePerformanceSupported": False,
        "SupportedUsageClasses": ["on-demand", "spot"],
        "VCpuInfo": {
            "DefaultVCpus": 16,
            "DefaultCores": 16,
            "DefaultThreadsPerCore": 1,
        },
        "MemoryInfo": {"SizeInMiB": 131072},
        "ProcessorInfo": {
            "SupportedArchitectures": ["arm64"],
            "Manufacturer": "AWS",
            "SustainedClockSpeedInGhz": 2.8,
        },
        "InstanceStorageSupported": True,
        "InstanceStorageInfo": {
            "TotalSizeInGB": 950,
            "NvmeSupport": "required",
            "Disks": [{"SizeInGB": 950, "Count": 1, "Type": "ssd"}],
        },
        "EbsInfo": {
            "NvmeSupport": "required",
            "EbsOptimizedInfo": {
                "BaselineBandwidthInMbps": 5000,
                "MaximumBandwidthInMbps": 10000,
                "BaselineIops": 20000,
                "MaximumIops": 40000,
            },
        },
        "NetworkInfo": {
            "MaximumNetworkInterfaces": 8,
            "EnaSupport": "required",
            "EfaSupported": False,
            "DefaultNetworkCardIndex": 0,
            "NetworkCards": [
                {
                    "NetworkCardIndex": 0,
                    "BaselineBandwidthInGbps": 7.5,
                    "PeakBandwidthInGbps": 15.0,
                }
            ],
        },
    }
    info.update(overrides)
    return info


def _paginated(*pages: dict[str, Any]) -> MagicMock:
    mock_ec2 = MagicMock()
    mock_paginator = MagicMock()
    mock_ec2.get_paginator.return_value = mock_paginator
    mock_paginator.paginate.return_value = list(pages)
    return mock_ec2


def test_instance_hardware_completo_com_smt_e_local_nvme_ssd() -> None:
    mock_ec2 = _paginated({"InstanceTypes": [_instance_info()]})

    hardware = ec2.instance_hardware(mock_ec2)["r8gd.4xlarge"]

    assert hardware["vcpu"] == 16
    assert hardware["cores"] == 16
    assert hardware["threads_per_core"] == 1
    assert hardware["smt_enabled"] is False
    assert hardware["memory_gb_hardware"] == 128.0
    assert hardware["architecture"] == "arm64"
    assert hardware["supports_spot"] is True
    assert hardware["storage"] == {
        "ebs_only": False,
        "local_nvme_ssd": True,
        "total_gb": 950,
        "nvme": "required",
        "disks": [{"count": 1, "size_gb": 950, "type": "ssd"}],
    }
    assert hardware["ebs"]["burstable"] is True
    assert hardware["network"]["burstable"] is True
    assert hardware["gpu"] is None


def test_instance_hardware_x86_com_smt_e_hdd_nao_e_nvme_ssd() -> None:
    info = _instance_info(
        InstanceType="d3.xlarge",
        VCpuInfo={"DefaultVCpus": 4, "DefaultCores": 2, "DefaultThreadsPerCore": 2},
        InstanceStorageSupported=True,
        InstanceStorageInfo={
            "TotalSizeInGB": 6000,
            "NvmeSupport": "unsupported",
            "Disks": [{"SizeInGB": 2000, "Count": 3, "Type": "hdd"}],
        },
    )
    mock_ec2 = _paginated({"InstanceTypes": [info]})

    hw = ec2.instance_hardware(mock_ec2)["d3.xlarge"]
    assert hw["smt_enabled"] is True
    assert hw["storage"]["local_nvme_ssd"] is False


def test_instance_hardware_ebs_only() -> None:
    info = _instance_info(InstanceType="m5.large", InstanceStorageSupported=False)
    del info["InstanceStorageInfo"]
    mock_ec2 = _paginated({"InstanceTypes": [info]})

    storage = ec2.instance_hardware(mock_ec2)["m5.large"]["storage"]
    assert storage == {
        "ebs_only": True,
        "local_nvme_ssd": False,
        "total_gb": None,
        "nvme": None,
        "disks": [],
    }


def test_instance_hardware_supports_spot_lista_vazia_e_false_nao_none() -> None:
    info = _instance_info(InstanceType="u-6tb1.metal", SupportedUsageClasses=[])
    mock_ec2 = _paginated({"InstanceTypes": [info]})

    assert ec2.instance_hardware(mock_ec2)["u-6tb1.metal"]["supports_spot"] is False


def test_instance_hardware_gpu_e_campos_ausentes() -> None:
    gpu_info = _instance_info(
        InstanceType="g5.xlarge",
        GpuInfo={
            "Gpus": [{"Name": "A10G", "Manufacturer": "NVIDIA", "Count": 1}],
            "TotalGpuMemoryInMiB": 24576,
        },
    )
    mock_ec2 = _paginated({"InstanceTypes": [gpu_info, {"InstanceType": "m1.small"}]})

    result = ec2.instance_hardware(mock_ec2)
    assert result["g5.xlarge"]["gpu"] == {
        "name": "A10G",
        "manufacturer": "NVIDIA",
        "count": 1,
        "memory_total_gb": 24.0,
    }
    assert result["m1.small"]["smt_enabled"] is None
    assert result["m1.small"]["supports_spot"] is None
    assert result["m1.small"]["storage"]["local_nvme_ssd"] is None


def test_architecture_e_network_card_padrao() -> None:
    info = _instance_info(
        InstanceType="m1.small",
        ProcessorInfo={"SupportedArchitectures": ["i386", "x86_64"]},
        NetworkInfo={
            "DefaultNetworkCardIndex": 1,
            "NetworkCards": [
                {
                    "NetworkCardIndex": 0,
                    "BaselineBandwidthInGbps": 1.0,
                    "PeakBandwidthInGbps": 2.0,
                },
                {
                    "NetworkCardIndex": 1,
                    "BaselineBandwidthInGbps": 50.0,
                    "PeakBandwidthInGbps": 50.0,
                },
            ],
        },
    )
    mock_ec2 = _paginated({"InstanceTypes": [info]})
    hw = ec2.instance_hardware(mock_ec2)["m1.small"]
    assert hw["architecture"] == "x86_64"
    assert hw["network"]["baseline_gbps"] == 50.0
    assert hw["network"]["burstable"] is False


def test_availability_zone_ids_sucesso_e_fallback_sem_permissao() -> None:
    """DescribeAvailabilityZones devolve mapa; sem permissão faz fallback limpo."""
    mock_ec2 = MagicMock()
    mock_ec2.describe_availability_zones.return_value = {
        "AvailabilityZones": [
            {"ZoneName": "sa-east-1a", "ZoneId": "sae1-az3"},
            {"ZoneName": "sa-east-1b", "ZoneId": "sae1-az1"},
        ]
    }
    assert ec2.availability_zone_ids(mock_ec2) == {
        "sa-east-1a": "sae1-az3",
        "sa-east-1b": "sae1-az1",
    }

    mock_ec2.describe_availability_zones.side_effect = ClientError(
        {"Error": {"Code": "UnauthorizedOperation", "Message": "denied"}},
        "DescribeAvailabilityZones",
    )
    assert ec2.availability_zone_ids(mock_ec2) == {}

    mock_ec2.describe_availability_zones.side_effect = ClientError(
        {"Error": {"Code": "InternalError", "Message": "boom"}},
        "DescribeAvailabilityZones",
    )
    with pytest.raises(ClientError):
        ec2.availability_zone_ids(mock_ec2)


def test_ec2_contrato_botocore_stubber() -> None:
    """Valida assinaturas reais de EC2 (Types, Offerings e AZs) via Stubber."""
    client = boto3.client("ec2", region_name="sa-east-1")
    with Stubber(client) as stubber:
        stubber.add_response(
            "describe_instance_types",
            {"InstanceTypes": [_instance_info()]},
            {},
        )
        stubber.add_response(
            "describe_instance_type_offerings",
            {
                "InstanceTypeOfferings": [
                    {"InstanceType": "r8gd.4xlarge", "Location": "sa-east-1a"},
                    {"InstanceType": "r8gd.4xlarge", "Location": "sa-east-1b"},
                ]
            },
            {"LocationType": "availability-zone"},
        )
        stubber.add_response(
            "describe_availability_zones",
            {
                "AvailabilityZones": [
                    {"ZoneName": "sa-east-1a", "ZoneId": "sae1-az3"},
                    {"ZoneName": "sa-east-1b", "ZoneId": "sae1-az1"},
                ]
            },
            {"Filters": [{"Name": "zone-type", "Values": ["availability-zone"]}]},
        )

        hw = ec2.instance_hardware(client)
        zones = ec2.availability_zones(client)
        az_ids = ec2.availability_zone_ids(client)

    assert "r8gd.4xlarge" in hw
    assert zones == {"r8gd.4xlarge": ["sa-east-1a", "sa-east-1b"]}
    assert az_ids == {"sa-east-1a": "sae1-az3", "sa-east-1b": "sae1-az1"}
