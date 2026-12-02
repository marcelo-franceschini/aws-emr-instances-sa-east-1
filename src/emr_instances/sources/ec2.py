"""Catálogo de hardware e AZs (ec2:DescribeInstanceTypes / Offerings / AZs).

Fonte da verdade para hardware: vCPU, núcleos físicos, SMT, memória, disco,
EBS, rede, clock e GPU. Vem tudo numérico e estruturado, dispensando parsear
strings da Price List API.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, get_args

from botocore.exceptions import ClientError

from emr_instances.models import (
    Architecture,
    DiskMediaType,
    DiskSpec,
    EbsHardware,
    GpuSpec,
    HardwareSpec,
    Hypervisor,
    NetworkSpec,
    StorageSpec,
    SupportLevel,
)

if TYPE_CHECKING:
    from mypy_boto3_ec2 import EC2Client
    from mypy_boto3_ec2.type_defs import (
        EbsInfoTypeDef,
        EbsOptimizedInfoTypeDef,
        GpuDeviceInfoTypeDef,
        InstanceStorageInfoTypeDef,
        InstanceTypeInfoTypeDef,
        NetworkCardInfoTypeDef,
        NetworkInfoTypeDef,
        ProcessorInfoTypeDef,
        VCpuInfoTypeDef,
    )

__all__ = [
    "availability_zone_ids",
    "availability_zones",
    "empty_hardware",
    "instance_hardware",
]

logger = logging.getLogger(__name__)

# Arquiteturas em ordem de preferência: gerações antigas anunciam
# ["i386", "x86_64"] e o primeiro item da lista seria o rótulo errado.
_ARCHITECTURE_PRIORITY: tuple[Architecture, ...] = ("arm64", "x86_64", "i386")

# Mapas derivados diretamente dos `Literal` de `models.py` (fonte única da verdade).
_ARCHITECTURES: dict[str, Architecture] = {a: a for a in get_args(Architecture)}
_HYPERVISORS: dict[str, Hypervisor] = {h: h for h in get_args(Hypervisor)}
_SUPPORT_LEVELS: dict[str, SupportLevel] = {s: s for s in get_args(SupportLevel)}
_DISK_TYPES: dict[str, DiskMediaType] = {d: d for d in get_args(DiskMediaType)}


def _parse_literal[T](value: str | None, lookup: Mapping[str, T]) -> T | None:
    """Valida e estreita uma string arbitrária da AWS para um `Literal` do domínio."""
    return lookup.get(value) if value is not None else None


def instance_hardware(ec2: EC2Client) -> dict[str, HardwareSpec]:
    """Mapeia {instance_type: HardwareSpec} para a região inteira."""
    hardware: dict[str, HardwareSpec] = {}
    paginator = ec2.get_paginator("describe_instance_types")
    for page in paginator.paginate():
        for info in page["InstanceTypes"]:
            instance_type = info.get("InstanceType")
            if instance_type:
                hardware[instance_type] = _build_hardware(info)
    return hardware


def availability_zones(ec2: EC2Client) -> dict[str, list[str]]:
    """Mapeia {instance_type: [az, ...]} com as AZs que ofertam cada tipo."""
    zones: dict[str, set[str]] = {}
    paginator = ec2.get_paginator("describe_instance_type_offerings")
    for page in paginator.paginate(LocationType="availability-zone"):
        for offering in page["InstanceTypeOfferings"]:
            instance_type = offering.get("InstanceType")
            location = offering.get("Location")
            if instance_type and location:
                zones.setdefault(instance_type, set()).add(location)
    return {instance_type: sorted(azs) for instance_type, azs in zones.items()}


def availability_zone_ids(ec2: EC2Client) -> dict[str, str]:
    """Mapeia {zone_name: zone_id} via `ec2:DescribeAvailabilityZones`.

    É a fonte autoritativa para desacoplar os IDs de AZ do histórico spot. Caso
    a política IAM ainda não conceda `ec2:DescribeAvailabilityZones`, registra
    aviso e devolve `{}` para que o collector use o mapa do histórico spot como
    fallback transparente.
    """
    try:
        response = ec2.describe_availability_zones(
            Filters=[{"Name": "zone-type", "Values": ["availability-zone"]}]
        )
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"UnauthorizedOperation", "AccessDenied", "AccessDeniedException"}:
            logger.warning(
                "Sem permissão para ec2:DescribeAvailabilityZones (%s); "
                "usando fallback via histórico spot.",
                code,
            )
            return {}
        raise

    zone_ids: dict[str, str] = {}
    for az in response.get("AvailabilityZones", []):
        name = az.get("ZoneName")
        zone_id = az.get("ZoneId")
        if name and zone_id:
            zone_ids[name] = zone_id
    return zone_ids


def empty_hardware() -> HardwareSpec:
    """HardwareSpec só de ausências, para o tipo que o EC2 não devolveu."""
    return {
        "vcpu": None,
        "cores": None,
        "threads_per_core": None,
        "smt_enabled": None,
        "memory_gb_hardware": None,
        "architecture": None,
        "processor_manufacturer": None,
        "clock_ghz_sustained": None,
        "current_generation": None,
        "bare_metal": None,
        "hypervisor": None,
        "burstable_performance": None,
        "supports_spot": None,
        "storage": {
            "ebs_only": None,
            "local_nvme_ssd": None,
            "total_gb": None,
            "nvme": None,
            "disks": [],
        },
        "ebs": {
            "baseline_mbps": None,
            "maximum_mbps": None,
            "baseline_iops": None,
            "maximum_iops": None,
            "burstable": None,
            "nvme": None,
        },
        "network": {
            "baseline_gbps": None,
            "peak_gbps": None,
            "burstable": None,
            "max_interfaces": None,
            "ena": None,
            "efa": None,
        },
        "gpu": None,
    }


def _build_hardware(info: InstanceTypeInfoTypeDef) -> HardwareSpec:
    """Traduz um InstanceTypeInfo da API para o nosso HardwareSpec."""
    vcpu: VCpuInfoTypeDef = info.get("VCpuInfo", {})
    processor: ProcessorInfoTypeDef = info.get("ProcessorInfo", {})
    usage_classes = info.get("SupportedUsageClasses")
    threads_per_core = vcpu.get("DefaultThreadsPerCore")
    return {
        "vcpu": vcpu.get("DefaultVCpus"),
        "cores": vcpu.get("DefaultCores"),
        "threads_per_core": threads_per_core,
        "smt_enabled": (threads_per_core > 1 if threads_per_core is not None else None),
        "memory_gb_hardware": _gib(info.get("MemoryInfo", {}).get("SizeInMiB")),
        "architecture": _architecture(processor.get("SupportedArchitectures", [])),
        "processor_manufacturer": processor.get("Manufacturer"),
        "clock_ghz_sustained": processor.get("SustainedClockSpeedInGhz"),
        "current_generation": info.get("CurrentGeneration"),
        "bare_metal": info.get("BareMetal"),
        "hypervisor": _parse_literal(info.get("Hypervisor"), _HYPERVISORS),
        "burstable_performance": info.get("BurstablePerformanceSupported"),
        "supports_spot": "spot" in usage_classes if usage_classes is not None else None,
        "storage": _build_storage(info),
        "ebs": _build_ebs(info),
        "network": _build_network(info),
        "gpu": _build_gpu(info),
    }


def _build_storage(info: InstanceTypeInfoTypeDef) -> StorageSpec:
    """Disco local. Em instância EBS-only tudo além de `ebs_only` fica vazio."""
    storage: InstanceStorageInfoTypeDef = info.get("InstanceStorageInfo", {})
    supported = info.get("InstanceStorageSupported")
    ebs_only = not supported if supported is not None else None
    nvme = _parse_literal(storage.get("NvmeSupport"), _SUPPORT_LEVELS)
    disks: list[DiskSpec] = [
        {
            "count": disk.get("Count"),
            "size_gb": disk.get("SizeInGB"),
            "type": _parse_literal(disk.get("Type"), _DISK_TYPES),
        }
        for disk in storage.get("Disks", [])
    ]
    local_nvme_ssd: bool | None
    if ebs_only is True:
        local_nvme_ssd = False
    elif ebs_only is False:
        has_ssd = any(disk["type"] == "ssd" for disk in disks)
        local_nvme_ssd = nvme in ("required", "supported") and has_ssd
    else:
        local_nvme_ssd = None

    return {
        "ebs_only": ebs_only,
        "local_nvme_ssd": local_nvme_ssd,
        "total_gb": storage.get("TotalSizeInGB"),
        "nvme": nvme,
        "disks": disks,
    }


def _build_ebs(info: InstanceTypeInfoTypeDef) -> EbsHardware:
    """Banda e IOPS de EBS. `optimized_by_default` não vem daqui — vem do EMR."""
    ebs: EbsInfoTypeDef = info.get("EbsInfo", {})
    optimized: EbsOptimizedInfoTypeDef = ebs.get("EbsOptimizedInfo", {})
    baseline = optimized.get("BaselineBandwidthInMbps")
    maximum = optimized.get("MaximumBandwidthInMbps")
    return {
        "baseline_mbps": baseline,
        "maximum_mbps": maximum,
        "baseline_iops": optimized.get("BaselineIops"),
        "maximum_iops": optimized.get("MaximumIops"),
        "burstable": _burstable(baseline, maximum),
        "nvme": _parse_literal(ebs.get("NvmeSupport"), _SUPPORT_LEVELS),
    }


def _build_network(info: InstanceTypeInfoTypeDef) -> NetworkSpec:
    """Banda de rede da placa padrão, com baseline e pico separados."""
    network: NetworkInfoTypeDef = info.get("NetworkInfo", {})
    card = _default_network_card(network)
    baseline = card.get("BaselineBandwidthInGbps")
    peak = card.get("PeakBandwidthInGbps")
    return {
        "baseline_gbps": baseline,
        "peak_gbps": peak,
        "burstable": _burstable(baseline, peak),
        "max_interfaces": network.get("MaximumNetworkInterfaces"),
        "ena": _parse_literal(network.get("EnaSupport"), _SUPPORT_LEVELS),
        "efa": network.get("EfaSupported"),
    }


def _default_network_card(network: NetworkInfoTypeDef) -> NetworkCardInfoTypeDef:
    """Placa de rede padrão da instância, ou vazia se a API não trouxe nenhuma."""
    cards = network.get("NetworkCards", [])
    default_index = network.get("DefaultNetworkCardIndex", 0)
    for card in cards:
        if card.get("NetworkCardIndex") == default_index:
            return card
    return cards[0] if cards else {}


def _build_gpu(info: InstanceTypeInfoTypeDef) -> GpuSpec | None:
    """Primeiro modelo de GPU da instância, ou None quando não tem GPU."""
    gpu_info = info.get("GpuInfo")
    if not gpu_info:
        return None
    gpus = gpu_info.get("Gpus", [])
    gpu: GpuDeviceInfoTypeDef = gpus[0] if gpus else {}
    return {
        "name": gpu.get("Name"),
        "manufacturer": gpu.get("Manufacturer"),
        "count": gpu.get("Count"),
        "memory_total_gb": _gib(gpu_info.get("TotalGpuMemoryInMiB")),
    }


def _architecture(architectures: Sequence[str]) -> Architecture | None:
    """Reduz a lista de arquiteturas suportadas a um único rótulo válido."""
    for architecture in _ARCHITECTURE_PRIORITY:
        if architecture in architectures:
            return architecture
    for raw in architectures:
        parsed = _parse_literal(raw, _ARCHITECTURES)
        if parsed is not None:
            return parsed
    return None


def _burstable(baseline: float | None, maximum: float | None) -> bool | None:
    """True quando o teto supera o baseline; None quando falta um dos lados."""
    if baseline is None or maximum is None:
        return None
    return maximum > baseline


def _gib(mib: int | None) -> float | None:
    """Converte MiB para GiB com duas casas, preservando a ausência."""
    return round(mib / 1024, 2) if mib is not None else None
