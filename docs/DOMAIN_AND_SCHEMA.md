# Domínio EMR/FinOps, Schema v4 e Fórmulas

Este documento descreve o modelo de dados (**Schema v4**), a semântica de domínio para Amazon EMR / PySpark / FinOps, a precedência entre fontes da AWS e todas as fórmulas matemáticas usadas no bloco `derived`.

> **Quer apenas gerar ou copiar consultas `jq`?** Acesse o guia compacto **[`JQ_GUIDE.md`](JQ_GUIDE.md)** (também publicado na branch `data`), com todas as 9 receitas validadas automaticamente no CI.

---

## 1. Anatomia do Schema v4 (Diagrama ER)

O contrato formal único está em [`src/emr_instances/schemas/instances.v4.schema.json`](../src/emr_instances/schemas/instances.v4.schema.json) (`additionalProperties: false` em todos os objetos; nenhuma chave é omitida — dado ausente é sempre `null` e coleção vazia é `[]`).

```mermaid
erDiagram
    Payload ||--|{ InstanceRecord : "instances (ordenado por instance_type)"
    Payload {
        string region
        string release_label
        int schema_version "const: 4"
        datetime generated_at
        object az_map "az_name -> az_id"
        number ebs_gp3_usd_per_gb_month "nullable"
        int instance_count
    }

    InstanceRecord ||--|| StaticSpec : "static (imutável)"
    InstanceRecord ||--|| PricingSpec : "pricing (datado)"
    InstanceRecord ||--o| YarnDefaults : "emr_yarn (nullable)"
    InstanceRecord ||--|| DerivedSpec : "derived (calculado)"
    InstanceRecord {
        string instance_type PK
    }

    StaticSpec ||--|{ AvailabilityZoneRef : "availability_zones (ordenado por az_id)"
    StaticSpec ||--|| StorageSpec : "storage"
    StaticSpec ||--|| EbsSpec : "ebs"
    StaticSpec ||--|| NetworkSpec : "network"
    StaticSpec ||--o| GpuSpec : "gpu (nullable)"
    StorageSpec ||--o{ DiskSpec : "disks"

    PricingSpec ||--o| SpotInfo : "spot (mais barato)"
    PricingSpec ||--o{ SpotAzStats : "spot_by_az (ordenado por az_id)"
    PricingSpec ||--o| SpotInterruption : "spot_interruption (nullable)"

    AvailabilityZoneRef {
        string az
        string az_id "nullable"
    }
    SpotAzStats {
        string az
        string az_id "nullable"
        number current_usd_hour
        int window_days
        number observed_days
        number min_usd_hour
        number mean_usd_hour
        number median_usd_hour
        number p95_usd_hour
        number max_usd_hour
        number stddev_usd_hour
        number mean_7d_usd_hour
        number p95_7d_usd_hour
        int price_changes
    }
```

### Evolução das Versões do Schema

| Versão | Resumo das mudanças |
| :---: | :--- |
| **1** | Registro plano de 9 campos, sem `schema_version`. |
| **2** | Separação por volatilidade em `static` e `pricing`, com catálogo completo de hardware. |
| **3** | Acréscimo de `pricing.emr_fee_usd_hour`, `pricing.spot_by_az`, `emr_yarn`, `derived` e IDs de AZ. |
| **4** | **Envelope:** `az_map`, `ebs_gp3_usd_per_gb_month`. **`static`:** `instance_family`, `family_generation`, `instance_size`, `smt_enabled`, `emr_ebs_storage_only`, `emr_is_64_bits_only`, `storage.local_nvme_ssd`, `availability_zones` pareado (`[{az, az_id}]`). **`spot_by_az`:** `observed_days`, `mean_7d_usd_hour`, `p95_7d_usd_hour`. **`derived`:** métricas por **core físico** (`*_per_core*`), por **GB de RAM física** (`*_per_memory_gb_hour`, cobrindo famílias novas sem tabela YARN), custos unitários em **Spot P95**, `total_on_demand_usd_per_normalization_unit_hour`, `os_emr_memory_overhead_gb`, `local_disk_gb_per_yarn_gb`, `spot_trend_7d_vs_30d_ratio` e `spot_az_spread_percent`. |

---

## 2. Universo e Precedência entre Fontes

Quando duas APIs da AWS expõem o mesmo conceito com formatos diferentes, o catálogo aplica uma precedência determinística:

```mermaid
flowchart LR
    emr["EMR ListSupportedInstanceTypes"] -->|"Define o UNIVERSO<br/>+ memory_gb_emr + flags EMR"| rec["InstanceRecord"]
    ec2["EC2 DescribeInstanceTypes<br/>+ Offerings + AZs"] -->|"Autoridade de HARDWARE numérico<br/>+ mapa canônico az_id"| rec
    pri["Price List API (us-east-1)"] -->|"On-Demand + EMR Fee + EBS gp3<br/>+ processor_name + normalization_factor"| rec
    spo["EC2 Spot History + Spot Advisor"] -->|"Spot vigente + distribuição 30d/7d<br/>+ faixa de interrupção 0..4"| rec
    yrn["Docs EMR (Task configuration)"] -->|"Memória real de contêiner YARN"| rec
```

- **Universo fechado pelo EMR:** instâncias ofertadas no EC2 em `sa-east-1` que o release do EMR não suporta ficam fora do catálogo.
- **Hardware vem do EC2, não da Price List:** o EC2 entrega campos estruturados numéricos; a Price List descreve discos em dezenas de strings heterogêneas e entra apenas para preço, `processor_name`, `family_category` e `normalization_factor`.
- **Blocos por volatilidade:** `static` é estável para um tipo; `pricing` varia diariamente (datado em `as_of`); `emr_yarn` varia por release do EMR; `derived` é recalculado a partir dos três.

---

## 3. Conceitos-Chave de EMR, PySpark e FinOps

### 3.1. As Três Camadas de Memória

Um erro clássico ao dimensionar executores Spark é usar a RAM nominal do EC2. O catálogo expõe as três camadas lado a lado:

```mermaid
flowchart LR
    hw["memory_gb_hardware<br/>RAM física da instância<br/>ex.: r8gd.4xlarge = 128 GiB"]
    emr["memory_gb_emr<br/>Informada pela API do EMR<br/>ex.: 122 GiB"]
    yarn["derived.yarn_memory_gb<br/>Alocável pelo NodeManager YARN<br/>ex.: 114 GiB (89,1%)"]
    ovh["derived.os_emr_memory_overhead_gb<br/>Reservado por SO + daemons EMR<br/>ex.: 14 GiB"]

    hw --> emr --> yarn
    hw -.->|"diferença real"| ovh
```

Para calcular `spark.executor.memory` + `memoryOverhead` sem *YARN container preemption*, o teto real do nó é sempre **`derived.yarn_memory_gb`** (ou `emr_yarn.nodemanager_memory_mb`).

### 3.2. Comparação Justa: Graviton (ARM) vs x86 com SMT

Em cargas PySpark CPU-bound (compressão Parquet/ZSTD, serialização, joins e agregações intensas), comparar apenas `usd_per_vcpu_hour` distorce o resultado:

| Arquitetura | Exemplo | `vcpu` | `cores` físicos | `threads_per_core` | `smt_enabled` | Relação custo/core vs custo/vCPU |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| **AWS Graviton (ARM64)** | `r8gd.4xlarge` | 16 | **16** | 1 | `false` | `1x` (1 vCPU = 1 core físico) |
| **x86_64 com Hyper-Threading** | `r7i.4xlarge` | 16 | **8** | 2 | `true` | **`2x`** (2 vCPUs disputam 1 core físico) |

Por isso o Schema v4 expõe chaves dedicadas por core físico (`yarn_memory_gb_per_core`, `total_spot_usd_per_core_hour`, `total_spot_p95_usd_per_core_hour`, `total_on_demand_usd_per_core_hour`).

### 3.3. Spot Ponderado pelo Tempo, Tendência 7d vs 30d e Spread entre AZs

- **Ponderação temporal (*step-function*):** a AWS não registra preços Spot em intervalos fixos — ela grava apenas eventos de mudança (e repetições irregulares). Cada preço é ponderado pela duração exata em segundos em que vigorou dentro de `[now - window_days, now]`.
- **Spot P95 para orçamento:** o preço vigente (`total_spot_usd_hour`) pode refletir um vale momentâneo. As métricas `total_spot_p95_usd_per_*` usam o percentil 95 da janela (30 dias) na AZ do spot mais barato.
- **Tendência recente (`spot_trend_7d_vs_30d_ratio`):** compara `mean_7d_usd_hour / mean_usd_hour` na AZ do spot, usando o mesmo histórico já carregado em memória:
  - `< 0.95`: preço Spot esfriando na última semana;
  - `0.95 – 1.05`: estável;
  - `> 1.05`: tendência de alta recente (atenção ao orçamento e risco de interrupção).
- **Spread entre AZs (`spot_az_spread_percent`):** dispersão percentual entre a AZ mais cara e a mais barata no Spot vigente. Fundamental para **EMR Instance Fleets** (`price-capacity-optimized`), onde o cluster pode provisionar na 2ª ou 3ª AZ quando falta capacidade na 1ª.
- **Portabilidade entre contas AWS:** nomes de AZ (`sa-east-1a/b/c`) mudam de uma conta para outra; apenas `az_id` (`sae1-az1/2/3`) é global. Toda ordenação (`static.availability_zones`, `pricing.spot_by_az`, `az_map`) e todo desempate (`pricing.spot`) usam `az_id` canônico.

### 3.4. Shuffle Spark: SSD NVMe Local vs EBS `gp3`

- Instâncias com `static.storage.local_nvme_ssd == true` oferecem disco efêmero de altíssima vazão para *shuffle/spill* sem custo extra de EBS.
- `derived.local_disk_gb_per_yarn_gb` mostra quantos GB de disco local existem por GB de memória YARN (`0.0` em EBS-only quando YARN é conhecido), ajudando a evitar *disk full* em jobs pesados.
- Para comparar candidatas EBS-only de forma justa contra NVMe local, o envelope traz `ebs_gp3_usd_per_gb_month` (USD/GB-mês):

$$\text{custo\_ebs\_usd\_hora} = \frac{\text{volume\_gb} \times \text{ebs\_gp3\_usd\_per\_gb\_month}}{730}$$

### 3.5. Taxa do EMR e Faixas de Interrupção

- **Taxa do EMR no Spot:** `emr_fee_usd_hour` incide tanto sobre On-Demand quanto sobre Spot. Todos os campos `derived.total_*` somam EC2 + EMR; se faltar `emr_fee_usd_hour`, o total fica `null` para nunca distorcer rankings.
- **Faixas `spot_interruption.interruption_rate` (Spot Bid Advisor):**

| Valor | Frequência de interrupção (30d) | Perfil recomendado |
| :---: | :--- | :--- |
| `0` | `< 5%` | Core/Task Spot de alta estabilidade |
| `1` | `5% – 10%` | Excelente para Task nodes e Instance Fleets |
| `2` | `10% – 15%` | Aceitável em Fleets diversificados com checkpoints |
| `3` | `15% – 20%` | Apenas Task nodes tolerantes a reprocessamento |
| `4` | `> 20%` | Evitar para jobs longos sem diversificação forte |

---

## 4. Tabela Completa de Fórmulas do Bloco `derived`

Todos os intermediários (`raw_yarn_gb`, somas `EC2 + EMR`) são mantidos em precisão total e arredondados **apenas na saída**, eliminando duplo arredondamento.

| Campo em `derived` | Fórmula | Casas | Quando vira `null` |
| :--- | :--- | :---: | :--- |
| `memory_gb_per_vcpu` | `memory_gb_hardware / vcpu` | 3 | Falta RAM hardware ou `vcpu <= 0` |
| `memory_gb_emr_per_vcpu` | `memory_gb_emr / vcpu` | 3 | Falta RAM EMR ou `vcpu <= 0` |
| `yarn_memory_gb` | `nodemanager_memory_mb / 1024` | 3 | `emr_yarn` é `null` |
| `yarn_memory_gb_per_vcpu` | `raw_yarn_gb / vcpu` | 3 | Falta YARN ou `vcpu` |
| `yarn_memory_gb_per_core` | `raw_yarn_gb / cores` | 3 | Falta YARN ou `cores` |
| `yarn_memory_share_of_hardware` | `raw_yarn_gb / memory_gb_hardware` | 3 | Falta YARN ou RAM hardware |
| `os_emr_memory_overhead_gb` | `memory_gb_hardware - raw_yarn_gb` | 3 | Falta RAM hardware ou YARN |
| `local_disk_gb_per_vcpu` | `0.0` se `ebs_only`; senão `storage.total_gb / vcpu` | 3 | Falta `total_gb` ou `vcpu` |
| `local_disk_gb_per_yarn_gb` | `0.0` se `ebs_only` e YARN existe; senão `storage.total_gb / raw_yarn_gb` | 3 | Falta YARN ou `total_gb` |
| `ebs_baseline_mbps_per_vcpu` | `ebs.baseline_mbps / vcpu` | 3 | Falta banda EBS ou `vcpu` |
| `network_baseline_gbps_per_vcpu` | `network.baseline_gbps / vcpu` | 3 | Falta banda rede ou `vcpu` |
| `total_on_demand_usd_hour` | `on_demand_usd_hour + emr_fee_usd_hour` | 6 | Falta On-Demand ou taxa EMR |
| `total_spot_usd_hour` | `spot.usd_hour + emr_fee_usd_hour` | 6 | Falta Spot ou taxa EMR |
| `total_spot_p95_usd_hour` | `az_stats.p95_usd_hour + emr_fee_usd_hour` | 6 | Falta estatística da AZ ou taxa EMR |
| `spot_discount_percent` | `(1 - spot.usd_hour / on_demand_usd_hour) * 100` | 1 | Falta Spot ou On-Demand |
| `spot_volatility_cv` | `az_stats.stddev_usd_hour / az_stats.mean_usd_hour` | 3 | Falta estatística da AZ |
| `spot_trend_7d_vs_30d_ratio` | `az_stats.mean_7d_usd_hour / az_stats.mean_usd_hour` | 3 | Falta estatística da AZ |
| `spot_az_spread_percent` | `((max_az - min_az) / min_az) * 100` | 1 | Menos de 2 AZs com preço Spot |
| `total_spot_usd_per_{vcpu,core,memory_gb,yarn_gb,normalization_unit}_hour` | `raw_total_spot / denominador` | 6 | Falta total Spot ou denominador |
| `total_spot_p95_usd_per_{vcpu,core,memory_gb,yarn_gb,normalization_unit}_hour` | `raw_total_spot_p95 / denominador` | 6 | Falta total Spot P95 ou denominador |
| `total_on_demand_usd_per_{vcpu,core,memory_gb,yarn_gb,normalization_unit}_hour` | `raw_total_on_demand / denominador` | 6 | Falta total On-Demand ou denominador |
