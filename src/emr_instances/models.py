"""Modelo de domínio — os TypedDicts abaixo definem o contrato JSON (Schema v4)."""

from __future__ import annotations

from typing import Literal, TypedDict

__all__ = [
    "SCHEMA_VERSION",
    "Architecture",
    "AvailabilityZoneRef",
    "DerivedSpec",
    "DiskMediaType",
    "DiskSpec",
    "EbsHardware",
    "EbsSpec",
    "GpuSpec",
    "HardwareSpec",
    "Hypervisor",
    "InstanceRecord",
    "NetworkSpec",
    "Payload",
    "PricingProduct",
    "PricingSpec",
    "SpotAzStats",
    "SpotInfo",
    "SpotInterruption",
    "StaticSpec",
    "StorageSpec",
    "SupportLevel",
    "YarnDefaults",
]

# Versão do formato gravado:
# - 1: registro plano de 9 campos, sem `schema_version`;
# - 2: blocos `static` e `pricing`, com catálogo completo de hardware;
# - 3: taxa do EMR, `spot_by_az`, `emr_yarn`, `derived` e IDs de AZ;
# - 4: AZs pareadas (`az` + `az_id`), `az_map` e `ebs_gp3_usd_per_gb_month` no
#      envelope, `instance_family`, `smt_enabled`, `local_nvme_ssd`, métricas
#      justas por core físico (Graviton vs x86) e custos unitários em P95.
SCHEMA_VERSION = 4

Architecture = Literal["arm64", "arm64_mac", "i386", "x86_64", "x86_64_mac"]
Hypervisor = Literal["nitro", "xen"]
SupportLevel = Literal["required", "supported", "unsupported"]
DiskMediaType = Literal["hdd", "ssd"]


class AvailabilityZoneRef(TypedDict):
    """Par nome da AZ (na conta coletora) e ID canônico global da AZ física."""

    az: str
    az_id: str | None


class SpotInfo(TypedDict):
    """Menor preço spot vigente e a AZ onde ele está.

    `az` é o nome da AZ na conta que coletou, e a AWS sorteia por conta qual AZ
    física recebe cada nome; `az_id` identifica a mesma AZ em qualquer conta.
    """

    usd_hour: float
    az: str
    az_id: str | None


class SpotAzStats(TypedDict):
    """Preço spot de uma AZ: o vigente agora e a distribuição na janela.

    As estatísticas são ponderadas pelo tempo em que cada preço esteve em vigor
    (o histórico da AWS não é amostragem regular), então um preço que durou dois
    dias pesa mais que um que durou dez minutos. `price_changes` conta só as
    trocas de valor dentro da janela.
    """

    az: str
    az_id: str | None
    current_usd_hour: float
    window_days: int
    observed_days: float
    min_usd_hour: float
    mean_usd_hour: float
    median_usd_hour: float
    p95_usd_hour: float
    max_usd_hour: float
    stddev_usd_hour: float
    mean_7d_usd_hour: float
    p95_7d_usd_hour: float
    price_changes: int


class YarnDefaults(TypedDict):
    """Padrões de YARN que o EMR aplica a um tipo de instância (coluna padrão).

    Vêm da página Task configuration da documentação, que segue o release mais
    recente do EMR. A coluna "com HBase" não entra. Um cluster que sobrescreve
    `yarn-site` tem outro valor efetivo.
    """

    nodemanager_memory_mb: int
    scheduler_max_allocation_mb: int | None
    scheduler_min_allocation_mb: int | None


class SpotInterruption(TypedDict):
    """Métricas do Spot Bid Advisor para o tipo na região."""

    savings_percent: int | None
    interruption_rate: int | None


class PricingProduct(TypedDict):
    """O que a Price List API sabe sobre um tipo: preço e três campos de catálogo."""

    usd_hour: float
    processor_name: str | None
    family_category: str | None
    normalization_factor: float | None


class DiskSpec(TypedDict):
    """Um grupo homogêneo de discos locais (instance store)."""

    count: int | None
    size_gb: int | None
    type: DiskMediaType | None


class StorageSpec(TypedDict):
    """Armazenamento local (instance store) da instância."""

    ebs_only: bool | None
    local_nvme_ssd: bool | None
    total_gb: int | None
    nvme: SupportLevel | None
    disks: list[DiskSpec]


class EbsHardware(TypedDict):
    """Parte do bloco `ebs` que vem do EC2 — ver EbsSpec para o bloco completo."""

    baseline_mbps: int | None
    maximum_mbps: int | None
    baseline_iops: int | None
    maximum_iops: int | None
    burstable: bool | None
    nvme: SupportLevel | None


class EbsSpec(EbsHardware):
    """Bloco `ebs` completo: hardware do EC2 mais `optimized_by_default` do EMR."""

    optimized_by_default: bool | None


class NetworkSpec(TypedDict):
    """Capacidade de rede da placa padrão da instância."""

    baseline_gbps: float | None
    peak_gbps: float | None
    burstable: bool | None
    max_interfaces: int | None
    ena: SupportLevel | None
    efa: bool | None


class GpuSpec(TypedDict):
    """Especificação da GPU da instância, quando presente."""

    name: str | None
    manufacturer: str | None
    count: int | None
    memory_total_gb: float | None


class HardwareSpec(TypedDict):
    """O que ec2:DescribeInstanceTypes sabe sobre um tipo de instância."""

    vcpu: int | None
    cores: int | None
    threads_per_core: int | None
    smt_enabled: bool | None
    memory_gb_hardware: float | None
    architecture: Architecture | None
    processor_manufacturer: str | None
    clock_ghz_sustained: float | None
    current_generation: bool | None
    bare_metal: bool | None
    hypervisor: Hypervisor | None
    burstable_performance: bool | None
    supports_spot: bool | None
    storage: StorageSpec
    ebs: EbsHardware
    network: NetworkSpec
    gpu: GpuSpec | None


class StaticSpec(TypedDict):
    """Tudo que não muda para um dado tipo de instância.

    Junta EMR, EC2, ofertas por AZ e Price List. `availability_zones` pareia
    cada nome de AZ com seu ID canônico (`az_id`), ordenada por `az_id`, evitando
    arrays paralelos desalinhados.
    """

    instance_family: str
    family_generation: int | None
    instance_size: str | None
    vcpu: int | None
    cores: int | None
    threads_per_core: int | None
    smt_enabled: bool | None
    memory_gb_emr: float | None
    memory_gb_hardware: float | None
    architecture: Architecture | None
    processor_manufacturer: str | None
    processor_name: str | None
    clock_ghz_sustained: float | None
    family_category: str | None
    family_id_emr: str | None
    emr_ebs_storage_only: bool | None
    emr_is_64_bits_only: bool | None
    current_generation: bool | None
    bare_metal: bool | None
    hypervisor: Hypervisor | None
    burstable_performance: bool | None
    normalization_factor: float | None
    supports_spot: bool | None
    availability_zones: list[AvailabilityZoneRef]
    storage: StorageSpec
    ebs: EbsSpec
    network: NetworkSpec
    gpu: GpuSpec | None


class PricingSpec(TypedDict):
    """Tudo que muda de um dia para o outro, sempre datado.

    `emr_fee_usd_hour` é cobrada por instância-hora além do EC2 tanto em
    On-Demand quanto em Spot. `spot` é o menor preço vigente entre as AZs (no
    empate, menor P95 e depois menor `az_id` canônico).
    """

    as_of: str
    on_demand_usd_hour: float | None
    emr_fee_usd_hour: float | None
    spot: SpotInfo | None
    spot_by_az: list[SpotAzStats]
    spot_interruption: SpotInterruption | None


class DerivedSpec(TypedDict):
    """Campos calculados a partir dos outros blocos, para filtrar via jq sem aritmética.

    Inclui métricas tanto por `vcpu` quanto por `core` físico (permitindo
    comparação justa entre Graviton/ARM sem SMT e x86 com hyperthreading),
    métricas unitárias de Spot em P95 para orçamento estável e overhead de
    memória reservada por SO/EMR.
    """

    memory_gb_per_vcpu: float | None
    memory_gb_emr_per_vcpu: float | None
    yarn_memory_gb: float | None
    yarn_memory_gb_per_vcpu: float | None
    yarn_memory_gb_per_core: float | None
    yarn_memory_share_of_hardware: float | None
    os_emr_memory_overhead_gb: float | None
    local_disk_gb_per_vcpu: float | None
    local_disk_gb_per_yarn_gb: float | None
    ebs_baseline_mbps_per_vcpu: float | None
    network_baseline_gbps_per_vcpu: float | None
    total_on_demand_usd_hour: float | None
    total_spot_usd_hour: float | None
    total_spot_p95_usd_hour: float | None
    spot_discount_percent: float | None
    spot_volatility_cv: float | None
    spot_trend_7d_vs_30d_ratio: float | None
    spot_az_spread_percent: float | None
    total_spot_usd_per_vcpu_hour: float | None
    total_spot_usd_per_core_hour: float | None
    total_spot_usd_per_memory_gb_hour: float | None
    total_spot_usd_per_yarn_gb_hour: float | None
    total_spot_usd_per_normalization_unit_hour: float | None
    total_spot_p95_usd_per_vcpu_hour: float | None
    total_spot_p95_usd_per_core_hour: float | None
    total_spot_p95_usd_per_memory_gb_hour: float | None
    total_spot_p95_usd_per_yarn_gb_hour: float | None
    total_spot_p95_usd_per_normalization_unit_hour: float | None
    total_on_demand_usd_per_vcpu_hour: float | None
    total_on_demand_usd_per_core_hour: float | None
    total_on_demand_usd_per_memory_gb_hour: float | None
    total_on_demand_usd_per_yarn_gb_hour: float | None
    total_on_demand_usd_per_normalization_unit_hour: float | None


class InstanceRecord(TypedDict):
    """Registro completo de um tipo de instância suportado pelo release do EMR."""

    instance_type: str
    static: StaticSpec
    pricing: PricingSpec
    emr_yarn: YarnDefaults | None
    derived: DerivedSpec


class Payload(TypedDict):
    """Envelope completo publicado em `instances_<region>.json`."""

    region: str
    release_label: str
    schema_version: int
    generated_at: str
    az_map: dict[str, str]
    ebs_gp3_usd_per_gb_month: float | None
    instance_count: int
    instances: list[InstanceRecord]
