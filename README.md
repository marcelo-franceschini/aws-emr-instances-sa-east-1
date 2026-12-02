# aws-emr-instances-sa-east-1

Catálogo diário, em **JSON único autossuficiente (Schema v4)**, das instâncias suportadas pelo Amazon EMR em São Paulo (`sa-east-1`): hardware real, preços On-Demand e Spot por AZ (janela de 30 dias + tendência recente de 7 dias), taxa EMR, memória efetiva de contêiner YARN, preço de referência EBS `gp3` e métricas FinOps prontas para **`jq`** e **LLMs**.

[![CI](https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1/actions/workflows/ci.yml/badge.svg)](https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1/actions/workflows/ci.yml)
[![Coleta diária](https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1/actions/workflows/daily.yml/badge.svg)](https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1/actions/workflows/daily.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![Schema v4](https://img.shields.io/badge/JSON%20Schema-Draft%202020--12%20(v4)-0A7E8C)
![License MIT](https://img.shields.io/badge/license-MIT-green)

---

### Artefatos publicados diariamente na branch [`data`](https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1/tree/data) (09:00 UTC)

| Artefato | URL direta (`raw`) | Finalidade |
| :--- | :--- | :--- |
| **`instances_sa-east-1.json`** | [Baixar JSON](https://raw.githubusercontent.com/marcelo-franceschini/aws-emr-instances-sa-east-1/data/instances_sa-east-1.json) | Catálogo completo validado (suporte multi-região opcional via `workflow_dispatch`) |
| **`instances.schema.json`** | [Baixar Schema](https://raw.githubusercontent.com/marcelo-franceschini/aws-emr-instances-sa-east-1/data/instances.schema.json) | Contrato formal **JSON Schema Draft 2020-12** (`additionalProperties: false`) |
| **`JQ_GUIDE.md`** | [Abrir Guia](https://raw.githubusercontent.com/marcelo-franceschini/aws-emr-instances-sa-east-1/data/JQ_GUIDE.md) | Guia compacto para engenheiros e LLMs com 9 receitas `jq` testadas no CI |

> **Portal de documentação técnica:** acesse [`docs/README.md`](docs/README.md) para diagramas completos de [Arquitetura e Sequência](docs/ARCHITECTURE.md), [Domínio EMR/FinOps e Diagrama ER](docs/DOMAIN_AND_SCHEMA.md), [Guia Rápido `jq` e Prompt LLM](docs/JQ_GUIDE.md), [Operação, OIDC e Runbook](docs/OPERATIONS.md) e [Qualidade e Testes](docs/QUALITY_AND_TESTING.md).

---

## Sumário

- [Por que este catálogo existe](#por-que-este-catálogo-existe)
- [Início rápido (30 segundos)](#início-rápido-30-segundos)
- [Arquitetura e fluxo de coleta](#arquitetura-e-fluxo-de-coleta)
- [Estrutura do Schema v4](#estrutura-do-schema-v4)
- [Consultas `jq` e uso com LLMs](#consultas-jq-e-uso-com-llms)
- [Referência rápida do CLI (`emr-collect`)](#referência-rápida-do-cli-emr-collect)
- [Documentação técnica (`docs/`)](#documentação-técnica-docs)
- [Estrutura do repositório](#estrutura-do-repositório)
- [Desenvolvimento e qualidade](#desenvolvimento-e-qualidade)
- [Deploy, IAM mínimo e OIDC](#deploy-iam-mínimo-e-oidc)
- [Licença e contato](#licença-e-contato)

---

## Por que este catálogo existe

Escolher instâncias para clusters Amazon EMR / PySpark exige cruzar sete fontes desconectadas que usam nomes, unidades e granularidades incompatíveis.

| Desafio no dia a dia | Sem o catálogo | Com `aws-emr-instances-sa-east-1` |
| :--- | :--- | :--- |
| **Múltiplas fontes AWS** | Consultar EMR, EC2, Price List (EC2 + EMR + EBS), Spot History, Spot Advisor e docs do YARN separadamente | **Um único JSON** unificado por `instance_type` para o release GA mais recente do EMR |
| **Graviton vs x86 (SMT)** | Comparar USD/vCPU distorce workloads CPU-bound (Graviton 1:1 vs x86 SMT 2:1) | `cores`, `smt_enabled` e custos normalizados **por core físico** (`*_per_core_hour`) |
| **Memória real do Spark** | Dimensionar executores sobre RAM física causa OOM ou subutilização | Separação explícita de **RAM física**, **RAM EMR**, **YARN real** (`yarn_memory_gb`) e **overhead SO/EMR** |
| **Volatilidade de Spot** | Decidir pelo preço spot pontual gera surpresas em picos | Estatísticas ponderadas pelo tempo (30d + tendência **7d/30d**), **Spot P95** e **spread entre AZs** |
| **Portabilidade de AZs** | `sa-east-1a` aponta para datacenters físicos diferentes em cada conta AWS | AZs pareadas `{az, az_id}` com IDs canônicos globais (`sae1-az1`, `sae1-az2`, `sae1-az3`) |
| **Uso com LLMs** | Colar megabytes de JSON no prompt estoura contexto e gera alucinação | Forneça apenas `JQ_GUIDE.md` + `instances.schema.json` e o LLM gera consultas `jq` exatas |

---

## Início rápido (30 segundos)

### 1. Consumir o catálogo publicado (`curl` + `jq`)

```bash
curl -fsSL https://raw.githubusercontent.com/marcelo-franceschini/aws-emr-instances-sa-east-1/data/instances_sa-east-1.json -o instances_sa-east-1.json

# Top 5 menor custo Spot P95 (EC2 + EMR) por GB de YARN com baixa interrupção (<= 10%)
jq '[.instances[]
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
    | sort_by(.p95_usd_per_yarn_gb_h) | .[:5]' instances_sa-east-1.json
```

### 2. Executar o coletor localmente (Python 3.12+ e `uv`)

```bash
git clone https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1.git
cd aws-emr-instances-sa-east-1
uv sync

# Coletar sa-east-1 (padrão)
AWS_PROFILE=sa-east-1 uv run emr-collect

# Coletar outra região para arbitragem de preço ou exportar o JSON Schema offline
AWS_PROFILE=sa-east-1 uv run emr-collect --region us-east-1
uv run emr-collect --dump-schema -
```

---

## Arquitetura e fluxo de coleta

O coletor segue **Clean Architecture em duas fases**: primeiro resolve o mapa canônico de AZs da região; depois dispara todas as fontes em paralelo com **cancelamento fail-fast** (incluindo `DescribeSpotPriceHistory` particionado em um stream por AZ, ~3x mais rápido). Antes de gravar qualquer byte em disco, o payload passa por um **portão duplo** (cobertura mínima das fontes + validação estrita contra JSON Schema Draft 2020-12) e é persistido de forma atômica (`tempfile` + `fsync` + `os.replace`).

```mermaid
flowchart LR
    az["Fase 1<br/>ec2:DescribeAvailabilityZones<br/>(mapa canônico az -> az_id)"]

    subgraph parallel["Fase 2 — Coleta Paralela Fail-Fast (ThreadPoolExecutor)"]
        emr["EMR API<br/>ListReleaseLabels<br/>ListSupportedInstanceTypes"]
        ec2["EC2 API<br/>DescribeInstanceTypes<br/>DescribeInstanceTypeOfferings"]
        spot["Spot History (1 stream/AZ)<br/>DescribeSpotPriceHistory<br/>(30d + subjanela 7d)"]
        price["Price List (us-east-1)<br/>EC2 On-Demand<br/>EMR Fee + EBS gp3"]
        pub["Fontes Públicas HTTPS<br/>(1 Session/worker)<br/>Spot Advisor + Doc YARN"]
    end

    az --> spot
    parallel --> merge["collector.py + derived.py<br/>junção + métricas FinOps<br/>(sem duplo arredondamento)"]
    merge --> gates["validation.py + schema.py<br/>portão de cobertura +<br/>JSON Schema Draft 2020-12"]
    gates -->|"OK"| out["reporting.py + storage.py<br/>diff semântico + Markdown +<br/>escrita atômica em disco"]
    gates -->|"Falha"| abort["exit 1<br/>nenhum arquivo sobrescrito"]
    out -->|"daily.yml (AWS OIDC)"| branch[("branch data<br/>JSON + Schema + JQ_GUIDE")]
```

> Diagramas detalhados de camadas, matriz de módulos, diagrama de sequência completo e taxonomia de erros estão em [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Estrutura do Schema v4

Cada registro em `.instances[]` é particionado em **quatro blocos ordenados por volatilidade**, e nenhuma chave jamais é omitida (ausência = `null`, lista vazia = `[]`). O contrato canônico único vive em [`src/emr_instances/schemas/instances.v4.schema.json`](src/emr_instances/schemas/instances.v4.schema.json).

```mermaid
flowchart LR
    root["InstanceRecord<br/>chave: instance_type"]
    root --> s["static<br/>(Hardware & Capacidades)<br/>CPU, cores, SMT, RAM,<br/>NVMe, EBS, rede, GPU, AZs"]
    root --> p["pricing<br/>(Mercado & Volatilidade)<br/>On-Demand, EMR fee, Spot<br/>30d + 7d por AZ, interrupção"]
    root --> y["emr_yarn<br/>(Padrões YARN EMR)<br/>NodeManager MB,<br/>max/min allocation MB"]
    root --> d["derived<br/>(Métricas FinOps Prontas)<br/>USD/core, USD/GB YARN,<br/>P95, tendência 7d/30d, spread"]
```

### Envelope do arquivo

| Campo | Tipo | Descrição |
| :--- | :--- | :--- |
| `region` | `string` | Região AWS coletada (ex.: `sa-east-1`). |
| `release_label` | `string` | Release GA do EMR utilizado (ex.: `emr-7.14.0`). |
| `schema_version` | `4` | Versão do contrato JSON. |
| `generated_at` | `string` (ISO 8601 UTC) | Timestamp da montagem do payload. |
| `az_map` | `object` (`az -> az_id`) | Mapa da conta coletora para IDs canônicos globais (`sae1-az1`, etc.). |
| `ebs_gp3_usd_per_gb_month` | `number \| null` | Preço de referência de armazenamento EBS `gp3` na região (USD/GB-mês). |
| `instance_count` | `integer` | Quantidade de registros em `instances`. |
| `instances` | `array<InstanceRecord>` | Registros ordenados alfabeticamente por `instance_type`. |

### Destaques FinOps do Schema v4

| Capacidade | Campos-chave | Aplicação prática |
| :--- | :--- | :--- |
| **Graviton vs x86 justo** | `.static.cores`, `.static.smt_enabled`, `.static.family_generation`, `.derived.total_*_usd_per_core_hour` | Compara poder computacional real em jobs Spark CPU-bound e filtra gerações recentes sem regex |
| **Dimensionamento Spark/YARN** | `.derived.yarn_memory_gb`, `.derived.os_emr_memory_overhead_gb`, `.derived.total_*_usd_per_memory_gb_hour` | Evita OOM com YARN real e mantém ranking por GB de RAM mesmo em famílias novas sem tabela YARN |
| **Shuffle NVMe vs EBS `gp3`** | `.static.storage.local_nvme_ssd`, `.derived.local_disk_gb_per_yarn_gb`, `.ebs_gp3_usd_per_gb_month` | Permite calcular TCO real de computação + disco de shuffle |
| **Risco e tendência Spot** | `.derived.total_spot_p95_usd_hour`, `.derived.spot_trend_7d_vs_30d_ratio`, `.pricing.spot_by_az[].observed_days` | Filtra instâncias com histórico consolidado, sem alta recente e baixo spread entre AZs |

### Exemplo de registro (`InstanceRecord`, Schema v4)

```json
{
  "instance_type": "r8gd.4xlarge",
  "static": {
    "instance_family": "r8gd",
    "family_generation": 8,
    "instance_size": "4xlarge",
    "vcpu": 16,
    "cores": 16,
    "threads_per_core": 1,
    "smt_enabled": false,
    "memory_gb_emr": 122.0,
    "memory_gb_hardware": 128.0,
    "architecture": "arm64",
    "processor_manufacturer": "AWS",
    "processor_name": "AWS Graviton4 Processor",
    "clock_ghz_sustained": 2.8,
    "family_category": "Memory optimized",
    "family_id_emr": "HI_MEM_CURRENT_GEN",
    "emr_ebs_storage_only": false,
    "emr_is_64_bits_only": true,
    "current_generation": true,
    "bare_metal": false,
    "hypervisor": "nitro",
    "burstable_performance": false,
    "normalization_factor": 32,
    "supports_spot": true,
    "availability_zones": [
      { "az": "sa-east-1a", "az_id": "sae1-az1" },
      { "az": "sa-east-1b", "az_id": "sae1-az2" },
      { "az": "sa-east-1c", "az_id": "sae1-az3" }
    ],
    "storage": {
      "ebs_only": false,
      "local_nvme_ssd": true,
      "total_gb": 950,
      "nvme": "required",
      "disks": [{ "count": 1, "size_gb": 950, "type": "ssd" }]
    },
    "ebs": {
      "baseline_mbps": 5000,
      "maximum_mbps": 10000,
      "baseline_iops": 20000,
      "maximum_iops": 40000,
      "burstable": true,
      "nvme": "required",
      "optimized_by_default": true
    },
    "network": {
      "baseline_gbps": 7.5,
      "peak_gbps": 15.0,
      "burstable": true,
      "max_interfaces": 8,
      "ena": "required",
      "efa": false
    },
    "gpu": null
  },
  "pricing": {
    "as_of": "2026-10-29T11:21:27.269435+00:00",
    "on_demand_usd_hour": 1.8616,
    "emr_fee_usd_hour": 0.29392,
    "spot": { "usd_hour": 0.7475, "az": "sa-east-1c", "az_id": "sae1-az3" },
    "spot_by_az": [
      {
        "az": "sa-east-1a",
        "az_id": "sae1-az1",
        "current_usd_hour": 1.077,
        "window_days": 30,
        "observed_days": 30.0,
        "min_usd_hour": 0.9607,
        "mean_usd_hour": 1.027004,
        "median_usd_hour": 1.0266,
        "p95_usd_hour": 1.0927,
        "max_usd_hour": 1.1535,
        "stddev_usd_hour": 0.03244,
        "mean_7d_usd_hour": 1.0412,
        "p95_7d_usd_hour": 1.089,
        "price_changes": 109
      },
      {
        "az": "sa-east-1c",
        "az_id": "sae1-az3",
        "current_usd_hour": 0.7475,
        "window_days": 30,
        "observed_days": 30.0,
        "min_usd_hour": 0.6446,
        "mean_usd_hour": 0.731311,
        "median_usd_hour": 0.6789,
        "p95_usd_hour": 0.9506,
        "max_usd_hour": 1.0172,
        "stddev_usd_hour": 0.097664,
        "mean_7d_usd_hour": 0.7385,
        "p95_7d_usd_hour": 0.92,
        "price_changes": 117
      }
    ],
    "spot_interruption": { "savings_percent": 46, "interruption_rate": 4 }
  },
  "emr_yarn": {
    "nodemanager_memory_mb": 116736,
    "scheduler_max_allocation_mb": 116736,
    "scheduler_min_allocation_mb": 1
  },
  "derived": {
    "memory_gb_per_vcpu": 8.0,
    "memory_gb_emr_per_vcpu": 7.625,
    "yarn_memory_gb": 114.0,
    "yarn_memory_gb_per_vcpu": 7.125,
    "yarn_memory_gb_per_core": 7.125,
    "yarn_memory_share_of_hardware": 0.891,
    "os_emr_memory_overhead_gb": 14.0,
    "local_disk_gb_per_vcpu": 59.375,
    "local_disk_gb_per_yarn_gb": 8.333,
    "ebs_baseline_mbps_per_vcpu": 312.5,
    "network_baseline_gbps_per_vcpu": 0.469,
    "total_on_demand_usd_hour": 2.15552,
    "total_spot_usd_hour": 1.04142,
    "total_spot_p95_usd_hour": 1.24452,
    "spot_discount_percent": 59.8,
    "spot_volatility_cv": 0.134,
    "spot_trend_7d_vs_30d_ratio": 1.01,
    "spot_az_spread_percent": 44.1,
    "total_spot_usd_per_vcpu_hour": 0.065089,
    "total_spot_usd_per_core_hour": 0.065089,
    "total_spot_usd_per_memory_gb_hour": 0.008136,
    "total_spot_usd_per_yarn_gb_hour": 0.009135,
    "total_spot_usd_per_normalization_unit_hour": 0.032544,
    "total_spot_p95_usd_per_vcpu_hour": 0.077783,
    "total_spot_p95_usd_per_core_hour": 0.077783,
    "total_spot_p95_usd_per_memory_gb_hour": 0.009723,
    "total_spot_p95_usd_per_yarn_gb_hour": 0.010917,
    "total_spot_p95_usd_per_normalization_unit_hour": 0.038891,
    "total_on_demand_usd_per_vcpu_hour": 0.13472,
    "total_on_demand_usd_per_core_hour": 0.13472,
    "total_on_demand_usd_per_memory_gb_hour": 0.01684,
    "total_on_demand_usd_per_yarn_gb_hour": 0.018908,
    "total_on_demand_usd_per_normalization_unit_hour": 0.06736
  }
}
```

> Diagrama ER completo, tabela de fórmulas matemáticas e precedência de fontes em [`docs/DOMAIN_AND_SCHEMA.md`](docs/DOMAIN_AND_SCHEMA.md).

---

## Consultas `jq` e uso com LLMs

Todas as **9 receitas canônicas** (incluindo Instance Fleets diversificados, TCO com 500 GB de EBS `gp3`, arbitragem multi-região `--slurpfile`, Master/Core On-Demand e gerações modernas com histórico Spot consolidado) + um **template pronto de prompt para LLMs** ficam em **[`docs/JQ_GUIDE.md`](docs/JQ_GUIDE.md)** — validado automaticamente no CI com `jq` real.

### Comparação justa Graviton vs x86 (Spot P95 por core físico)

```bash
jq '[.instances[]
     | select(.static.cores != null and .static.cores >= 8
              and .derived.total_spot_p95_usd_per_core_hour != null)
     | {instance_type,
        arch: .static.architecture,
        cores: .static.cores,
        smt: .static.smt_enabled,
        p95_usd_per_core_h: .derived.total_spot_p95_usd_per_core_hour}]
    | sort_by(.p95_usd_per_core_h) | .[:5]' instances_sa-east-1.json
```

### Spark com shuffle intenso (NVMe >= 3 GB/GB YARN) e Spot estável (7d/30d <= 1.05)

```bash
jq '[.instances[]
     | select(.static.storage.local_nvme_ssd == true
              and .derived.local_disk_gb_per_yarn_gb != null
              and .derived.local_disk_gb_per_yarn_gb >= 3
              and .derived.spot_trend_7d_vs_30d_ratio != null
              and .derived.spot_trend_7d_vs_30d_ratio <= 1.05
              and .derived.total_spot_p95_usd_per_yarn_gb_hour != null)
     | {instance_type,
        nvme_per_yarn_gb: .derived.local_disk_gb_per_yarn_gb,
        trend_7d_30d: .derived.spot_trend_7d_vs_30d_ratio,
        az_spread_pct: .derived.spot_az_spread_percent,
        p95_usd_per_yarn_gb_h: .derived.total_spot_p95_usd_per_yarn_gb_hour}]
    | sort_by(.p95_usd_per_yarn_gb_h) | .[:5]' instances_sa-east-1.json
```

---

## Referência rápida do CLI (`emr-collect`)

```text
uv run emr-collect [--region REGION] [--release-label RELEASE_LABEL]
                   [--output OUTPUT] [--spot-days DAYS]
                   [--compare-with PREV_JSON] [--skip-if-unchanged]
                   [--summary-markdown SUMMARY_MD] [--dump-schema PATH]
                   [--no-validate-schema] [--log-level {DEBUG,INFO,WARNING,ERROR}]
```

### Comandos mais úteis

```bash
# Coleta padrão em sa-east-1 (gera instances_sa-east-1.json)
AWS_PROFILE=sa-east-1 uv run emr-collect

# Coleta idempotente com diff semântico e resumo Markdown (igual ao workflow diário)
AWS_PROFILE=sa-east-1 uv run emr-collect \
  --compare-with prev_instances.json \
  --skip-if-unchanged \
  --summary-markdown summary.md

# Fixar um release específico do EMR e janela Spot de 14 dias
AWS_PROFILE=sa-east-1 uv run emr-collect \
  --release-label emr-7.14.0 \
  --spot-days 14 \
  --log-level DEBUG

# Exportar o JSON Schema v4 canônico sem credenciais AWS (arquivo ou stdout)
uv run emr-collect --dump-schema instances.schema.json
uv run emr-collect --dump-schema -
```

### Flags e códigos de saída

| Flag | Padrão | Descrição |
| :--- | :--- | :--- |
| `--region` | `sa-east-1` | Região AWS coletada. |
| `--release-label` | GA mais recente | Release explícito do EMR (ex.: `emr-7.14.0`). |
| `--output` | `instances_<region>.json` | Caminho de destino (escrita atômica). |
| `--spot-days` | `30` | Janela do histórico Spot em dias (`>= 1`). |
| `--compare-with` | — | Snapshot anterior para diff semântico e maiores variações de preço. |
| `--skip-if-unchanged` | `false` | Não sobrescreve `--output` quando só timestamps voláteis mudaram. |
| `--summary-markdown` | — | Grava resumo operacional Markdown (ex.: `$GITHUB_STEP_SUMMARY`). |
| `--dump-schema` | — | Exporta o JSON Schema v4 canônico para `PATH` (ou `-` para stdout) offline. |
| `--no-validate-schema` | `false` | Desativa validação contra JSON Schema v4 antes de gravar. |
| `--log-level` | `INFO` | Verbosidade dos logs (`DEBUG`, `INFO`, `WARNING`, `ERROR`). |

| Código | Significado | Efeito em disco |
| :-: | :--- | :--- |
| `0` | Sucesso (ou `--dump-schema` / `--skip-if-unchanged`) | Arquivo gravado atomicamente (ou mantido intacto) |
| `1` | Falha operacional (API, cobertura, Schema v4 ou I/O) | **Nenhum arquivo sobrescrito** |
| `2` | Erro de argumento CLI ou configuração inválida | Nenhuma coleta iniciada |

---

## Documentação técnica (`docs/`)

| Documento | Conteúdo principal |
| :--- | :--- |
| **[`docs/README.md`](docs/README.md)** | Portal de documentação com guia de navegação por perfil |
| **[`docs/JQ_GUIDE.md`](docs/JQ_GUIDE.md)** | Mapa de caminhos, template de prompt para LLMs, armadilhas e 9 receitas `jq` validadas |
| **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** | Clean Architecture, matriz dos 17 módulos, diagrama de sequência paralelo e taxonomia de erros |
| **[`docs/DOMAIN_AND_SCHEMA.md`](docs/DOMAIN_AND_SCHEMA.md)** | Diagrama ER do Schema v4, 3 camadas de memória, fórmulas FinOps, Graviton vs x86 e EBS `gp3` |
| **[`docs/OPERATIONS.md`](docs/OPERATIONS.md)** | Receitas CLI, fluxo GitHub OIDC, política IAM mínima, tradução de `az_id` e runbook de incidentes |
| **[`docs/QUALITY_AND_TESTING.md`](docs/QUALITY_AND_TESTING.md)** | Pirâmide de 6 camadas (Stubber, Hypothesis, Schema, `jq`), regras Ruff/mypy e checklist de evolução |
| **[`docs/CHANGELOG_REFACTORING.md`](docs/CHANGELOG_REFACTORING.md)** | Histórico técnico consolidado da evolução arquitetural até o Schema v4 |

---

## Estrutura do repositório

```text
.
├── .github/
│   ├── dependabot.yml            atualizações semanais de GitHub Actions e uv
│   └── workflows/
│       ├── ci.yml                ruff, mypy --strict, receitas jq e pytest com cobertura >= 90%
│       └── daily.yml             coleta diária via AWS OIDC, multi-região opcional e publicação na data
├── docs/                         portal completo de arquitetura, domínio, jq, operação e testes
├── src/emr_instances/
│   ├── cli/collect.py            entrypoint CLI `emr-collect`
│   ├── aws.py                    clients boto3 (retry adaptativo + connection pool)
│   ├── collector.py              orquestração paralela fail-fast com sessão HTTP por worker
│   ├── config.py                 `CollectConfig` imutável e validado
│   ├── derived.py                cálculos FinOps puros (sem duplo arredondamento)
│   ├── errors.py                 hierarquia tipada de exceções de domínio
│   ├── http.py                   `requests.Session` dedicada com retry exponencial
│   ├── models.py                 TypedDicts e Literals do Schema v4
│   ├── py.typed                  marcador PEP 561
│   ├── reporting.py              diff semântico, movers de preço e resumo Markdown
│   ├── schema.py                 carregamento, `--dump-schema` e validação Draft 2020-12
│   ├── schemas/                  JSON Schema v4 canônico único empacotado no wheel
│   ├── storage.py                I/O atômico (`tempfile` + `fsync` + `os.replace`)
│   ├── validation.py             portão exaustivo de cobertura das fontes
│   └── sources/                  emr.py, ec2.py, pricing.py, spot.py, yarn.py
├── tests/                        unitários, Stubber, Hypothesis, Schema v4 e receitas jq
├── LICENSE                       MIT
└── pyproject.toml                dependências, ruff, mypy --strict e pytest-cov
```

---

## Desenvolvimento e qualidade

```bash
uv sync --frozen --dev
uv run ruff format --check .
uv run ruff check .
uv run mypy .
REQUIRE_JQ=1 uv run pytest --cov=emr_instances --cov-report=term-missing --cov-fail-under=90
```

A suíte é 100% offline e combina testes unitários puros, contrato AWS com `botocore.stub.Stubber`, property-based testing com `hypothesis`, validação Draft 2020-12 e execução real das receitas `jq` de `docs/JQ_GUIDE.md`. Veja detalhes em [`docs/QUALITY_AND_TESTING.md`](docs/QUALITY_AND_TESTING.md).

---

## Deploy, IAM mínimo e OIDC

O workflow diário (`.github/workflows/daily.yml`) autentica na AWS exclusivamente via **GitHub OIDC** (`permissions: id-token: write` + `role-to-assume: ${{ secrets.AWS_ROLE_ARN }}`), eliminando chaves estáticas, suporta coleta multi-região via `workflow_dispatch` (`regions`) e funciona também em forks privados (`GH_TOKEN` no fetch da branch `data`).

### Política IAM mínima (7 ações somente leitura)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "EmrList",
      "Effect": "Allow",
      "Action": [
        "elasticmapreduce:ListSupportedInstanceTypes",
        "elasticmapreduce:ListReleaseLabels"
      ],
      "Resource": "*"
    },
    {
      "Sid": "Pricing",
      "Effect": "Allow",
      "Action": [
        "pricing:GetProducts",
        "ec2:DescribeSpotPriceHistory"
      ],
      "Resource": "*"
    },
    {
      "Sid": "Ec2InstanceCatalog",
      "Effect": "Allow",
      "Action": [
        "ec2:DescribeInstanceTypes",
        "ec2:DescribeInstanceTypeOfferings",
        "ec2:DescribeAvailabilityZones"
      ],
      "Resource": "*"
    }
  ]
}
```

> O passo a passo completo de criação do OIDC Provider, Trust Policy restrita à branch `master`, tradução de `az_id` na sua conta e árvore de decisão para incidentes está em [`docs/OPERATIONS.md`](docs/OPERATIONS.md).

---

## Licença e contato

Distribuído sob a licença **MIT** — consulte [`LICENSE`](LICENSE).

Mantido por [@marcelo-franceschini](https://github.com/marcelo-franceschini). Dúvidas, correções nos dados e sugestões: [GitHub Issues](https://github.com/marcelo-franceschini/aws-emr-instances-sa-east-1/issues).
