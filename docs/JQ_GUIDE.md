# Guia Rápido `jq` — Catálogo EMR (Schema v4)

Referência compacta e autossuficiente para engenheiros e LLMs gerarem consultas `jq` exatas sobre `instances_<region>.json` (contrato formal em `instances.schema.json`). Todas as receitas em blocos ```` ```jq ```` abaixo são **validadas automaticamente no CI** contra o JSON Schema v4 e executadas com `jq` real.

---

## 1. Download Rápido dos Artefatos (`branch data`)

```bash
BASE="https://raw.githubusercontent.com/marcelo-franceschini/aws-emr-instances-sa-east-1/data"
curl -fsSL "$BASE/instances_sa-east-1.json" -o instances_sa-east-1.json
curl -fsSL "$BASE/instances.schema.json"    -o instances.schema.json
curl -fsSL "$BASE/JQ_GUIDE.md"              -o JQ_GUIDE.md

# Conferir metadados do snapshot baixado
jq '{schema_version, region, release_label, generated_at, ebs_gp3_usd_per_gb_month, instance_count}' instances_sa-east-1.json
```

### Template de Prompt para LLMs

Em vez de enviar o catálogo JSON inteiro para o contexto de um LLM, anexe apenas este arquivo (`JQ_GUIDE.md`) — e opcionalmente `instances.schema.json` — com o prompt abaixo:

```text
Use exclusivamente os caminhos e regras de JQ_GUIDE.md (Schema v4) para gerar um comando `jq`
executável sobre `instances_sa-east-1.json` respondendo ao requisito abaixo.
Sempre filtre `!= null` antes de comparações `<`/`<=`, use `az_id` (nunca nome de AZ entre contas)
e priorize `total_spot_p95_usd_per_*_hour` ou `total_on_demand_usd_per_*_hour` para rankings FinOps.

Requisito: <descreva aqui seu workload Spark/EMR, SLA, memória/core, shuffle NVMe e AZs>
```

---

## 2. Mapa de Caminhos (Schema v4)

- **Envelope:** `.region`, `.release_label`, `.schema_version` (`4`), `.generated_at`, `.az_map` (`{az_name: az_id}`), `.ebs_gp3_usd_per_gb_month`, `.instance_count`, `.instances[]`
- **Chave:** `.instance_type` (ex.: `"r8gd.4xlarge"`)
- **`.static`:** `.instance_family`, `.family_generation` (`int` \| `null`), `.instance_size` (`"4xlarge"`, `"metal"`, ...), `.vcpu`, `.cores`, `.threads_per_core`, `.smt_enabled`, `.memory_gb_emr`, `.memory_gb_hardware`, `.architecture` (`"arm64"` \| `"x86_64"` \| ...), `.processor_manufacturer`, `.processor_name`, `.clock_ghz_sustained`, `.family_category`, `.family_id_emr`, `.emr_ebs_storage_only`, `.emr_is_64_bits_only`, `.current_generation`, `.bare_metal`, `.hypervisor`, `.burstable_performance`, `.normalization_factor`, `.supports_spot`, `.availability_zones[]` (`{az, az_id}`), `.storage` (`{ebs_only, local_nvme_ssd, total_gb, nvme, disks[]}`), `.ebs` (`{baseline_mbps, maximum_mbps, baseline_iops, maximum_iops, burstable, nvme, optimized_by_default}`), `.network` (`{baseline_gbps, peak_gbps, burstable, max_interfaces, ena, efa}`), `.gpu` (`null` ou `{name, manufacturer, count, memory_total_gb}`)
- **`.pricing`:** `.as_of`, `.on_demand_usd_hour`, `.emr_fee_usd_hour`, `.spot` (`{usd_hour, az, az_id}`), `.spot_by_az[]` (`{az, az_id, current_usd_hour, window_days, observed_days, min_usd_hour, mean_usd_hour, median_usd_hour, p95_usd_hour, max_usd_hour, stddev_usd_hour, mean_7d_usd_hour, p95_7d_usd_hour, price_changes}`), `.spot_interruption` (`{savings_percent, interruption_rate}` onde `0=<5%`, `1=5-10%`, `2=10-15%`, `3=15-20%`, `4=>20%`)
- **`.emr_yarn`:** `null` ou `{nodemanager_memory_mb, scheduler_max_allocation_mb, scheduler_min_allocation_mb}`
- **`.derived`:** `.memory_gb_per_vcpu`, `.memory_gb_emr_per_vcpu`, `.yarn_memory_gb`, `.yarn_memory_gb_per_vcpu`, `.yarn_memory_gb_per_core`, `.yarn_memory_share_of_hardware`, `.os_emr_memory_overhead_gb`, `.local_disk_gb_per_vcpu`, `.local_disk_gb_per_yarn_gb`, `.ebs_baseline_mbps_per_vcpu`, `.network_baseline_gbps_per_vcpu`, `.total_on_demand_usd_hour`, `.total_spot_usd_hour`, `.total_spot_p95_usd_hour`, `.spot_discount_percent`, `.spot_volatility_cv`, `.spot_trend_7d_vs_30d_ratio`, `.spot_az_spread_percent`, `.total_spot_usd_per_{vcpu,core,memory_gb,yarn_gb,normalization_unit}_hour`, `.total_spot_p95_usd_per_{vcpu,core,memory_gb,yarn_gb,normalization_unit}_hour`, `.total_on_demand_usd_per_{vcpu,core,memory_gb,yarn_gb,normalization_unit}_hour`

---

## 3. Regras e Armadilhas de `jq` neste Catálogo

| # | Regra | Motivo |
| :-: | :--- | :--- |
| 1 | **Sempre filtre `!= null` antes de `<` ou `<=`** | No `jq`, `null <= 1` avalia como `true` e polui o topo de rankings ordenados. |
| 2 | **Nenhuma chave desaparece** | Dado ausente é `null` e lista vazia é `[]` — não precisa usar `has(...)` nem `// empty`. |
| 3 | **AZs são objetos pareados (`{az, az_id}`)** | Filtre com `.static.availability_zones \| any(.az_id == "sae1-az1")`; nunca compare nome `az` entre contas AWS distintas. |
| 4 | **`total_*` já soma EC2 + taxa EMR** | Fica `null` quando falta `emr_fee_usd_hour`, impedindo subestimar o TCO real de uma instância. |
| 5 | **Graviton vs x86 justo = por core físico** | Compare `*_per_core_hour`, `.static.cores` e `.static.smt_enabled` (Graviton tem 1 vCPU = 1 core; x86 SMT tem 2 vCPUs = 1 core). |

---

## 4. Receitas Canônicas (Validadas no CI)

Para executar qualquer receita abaixo localmente, passe o filtro entre aspas simples para `jq '<filtro>' instances_sa-east-1.json` (ou salve em um arquivo `.jq` e execute `jq -f consulta.jq instances_sa-east-1.json`).

### 4.1 Top 5 menor custo Spot P95 por GB de YARN (baixa interrupção)

```jq
[.instances[]
 | select(.derived.yarn_memory_gb_per_core != null
          and .derived.yarn_memory_gb_per_core >= 4
          and .derived.total_spot_p95_usd_per_yarn_gb_hour != null
          and .pricing.spot_interruption.interruption_rate != null
          and .pricing.spot_interruption.interruption_rate <= 1)
 | {instance_type,
    family: .static.instance_family,
    arch: .static.architecture,
    smt: .static.smt_enabled,
    p95_usd_per_yarn_gb_h: .derived.total_spot_p95_usd_per_yarn_gb_hour,
    az_id: .pricing.spot.az_id}]
| sort_by(.p95_usd_per_yarn_gb_h) | .[:5]
```

### 4.2 Comparação justa Graviton vs x86 por core físico (Spot P95)

```jq
[.instances[]
 | select(.static.cores != null and .static.cores >= 8
          and .derived.total_spot_p95_usd_per_core_hour != null)
 | {instance_type,
    arch: .static.architecture,
    cores: .static.cores,
    vcpu: .static.vcpu,
    smt: .static.smt_enabled,
    p95_usd_per_core_h: .derived.total_spot_p95_usd_per_core_hour}]
| sort_by(.p95_usd_per_core_h) | .[:5]
```

### 4.3 Spark com shuffle intenso: SSD NVMe local com margem (>= 3 GB NVMe / GB YARN)

```jq
[.instances[]
 | select(.static.storage.local_nvme_ssd == true
          and .derived.local_disk_gb_per_yarn_gb != null
          and .derived.local_disk_gb_per_yarn_gb >= 3
          and .derived.total_spot_p95_usd_per_yarn_gb_hour != null)
 | {instance_type,
    nvme_gb: .static.storage.total_gb,
    yarn_gb: .derived.yarn_memory_gb,
    nvme_per_yarn_gb: .derived.local_disk_gb_per_yarn_gb,
    p95_usd_per_yarn_gb_h: .derived.total_spot_p95_usd_per_yarn_gb_hour}]
| sort_by(.p95_usd_per_yarn_gb_h) | .[:5]
```

### 4.4 Spot estável: sem alta recente (7d/30d <= 1.05) e baixo spread entre AZs (<= 20%)

```jq
[.instances[]
 | select(.derived.total_spot_p95_usd_per_core_hour != null
          and .derived.spot_trend_7d_vs_30d_ratio != null
          and .derived.spot_trend_7d_vs_30d_ratio <= 1.05
          and (.derived.spot_az_spread_percent == null
               or .derived.spot_az_spread_percent <= 20))
 | {instance_type,
    trend_7d_30d: .derived.spot_trend_7d_vs_30d_ratio,
    az_spread_pct: .derived.spot_az_spread_percent,
    p95_usd_per_core_h: .derived.total_spot_p95_usd_per_core_hour}]
| sort_by(.p95_usd_per_core_h) | .[:5]
```

### 4.5 EMR Instance Fleet diversificado por família em uma AZ canônica

```jq
[.instances[]
 | select(.static.cores != null and .static.cores >= 8
          and .derived.yarn_memory_gb_per_core != null
          and .derived.yarn_memory_gb_per_core >= 4
          and .derived.total_spot_p95_usd_per_yarn_gb_hour != null
          and (.static.availability_zones | any(.az_id == "sae1-az1")))]
| group_by(.static.instance_family)
| map(min_by(.derived.total_spot_p95_usd_per_yarn_gb_hour))
| sort_by(.derived.total_spot_p95_usd_per_yarn_gb_hour)
| .[:5]
| map({instance_type,
       family: .static.instance_family,
       weighted_capacity: .static.normalization_factor,
       p95_usd_per_yarn_gb_h: .derived.total_spot_p95_usd_per_yarn_gb_hour})
```

### 4.6 Comparação de TCO Spot P95 + 500 GB de EBS gp3 (EBS-only vs NVMe local)

```jq
.ebs_gp3_usd_per_gb_month as $gp3
| [.instances[]
   | select(.derived.total_spot_p95_usd_hour != null
            and .static.cores != null and .static.cores >= 8)
   | ((if .static.storage.local_nvme_ssd == true or $gp3 == null
       then 0 else (500 * $gp3 / 730) end)) as $ebs_hour
   | {instance_type,
      local_nvme_ssd: .static.storage.local_nvme_ssd,
      compute_p95_h: .derived.total_spot_p95_usd_hour,
      ebs_500gb_h: ($ebs_hour * 10000 | round / 10000),
      effective_h: ((.derived.total_spot_p95_usd_hour + $ebs_hour) * 10000 | round / 10000)}]
| sort_by(.effective_h) | .[:5]
```

### 4.7 Arbitragem multi-região (`sa-east-1` vs `us-east-1` com `--slurpfile`)

```jq
# requires: --slurpfile us instances_us-east-1.json
($us[0].instances | map({(.instance_type): .derived.total_spot_p95_usd_hour}) | add) as $us_map
| [.instances[]
   | select(.derived.total_spot_p95_usd_hour != null
            and $us_map[.instance_type] != null
            and $us_map[.instance_type] > 0)
   | {instance_type,
      sa_p95_h: .derived.total_spot_p95_usd_hour,
      us_p95_h: $us_map[.instance_type],
      premium_pct: (((.derived.total_spot_p95_usd_hour / $us_map[.instance_type]) - 1) * 1000 | round / 10)}]
| sort_by(.premium_pct) | .[:5]
```

### 4.8 Master / Core On-Demand: menor custo total por core físico em AZ canônica

Útil para dimensionar nós **Master** ou **Core (HDFS)** que exigem On-Demand estável em uma AZ específica (com `az_id` portável entre contas AWS):

```jq
[.instances[]
 | select(.static.current_generation == true
          and .static.cores != null and .static.cores >= 8
          and .derived.total_on_demand_usd_per_core_hour != null
          and (.static.availability_zones | any(.az_id == "sae1-az3")))
 | {instance_type,
    arch: .static.architecture,
    cores: .static.cores,
    yarn_gb: .derived.yarn_memory_gb,
    od_total_h: .derived.total_on_demand_usd_hour,
    od_per_core_h: .derived.total_on_demand_usd_per_core_hour,
    od_per_yarn_gb_h: .derived.total_on_demand_usd_per_yarn_gb_hour}]
| sort_by(.od_per_core_h) | .[:5]
```

### 4.9 Gerações recentes (>= 7) com histórico Spot consolidado (>= 14d), incluindo famílias novas sem tabela YARN

Usa `total_spot_p95_usd_per_memory_gb_hour` (RAM física) para não excluir instâncias Graviton4/gen8 recém-lançadas enquanto a documentação de YARN da AWS ainda não foi atualizada:

```jq
[.instances[]
 | select(.static.family_generation != null and .static.family_generation >= 7
          and .derived.total_spot_p95_usd_per_memory_gb_hour != null
          and (.pricing.spot_by_az | any(.observed_days >= 14)))
 | {instance_type,
    gen: .static.family_generation,
    size: .static.instance_size,
    arch: .static.architecture,
    has_yarn_doc: (.emr_yarn != null),
    p95_usd_per_ram_gb_h: .derived.total_spot_p95_usd_per_memory_gb_hour}]
| sort_by(.p95_usd_per_ram_gb_h) | .[:5]
```
