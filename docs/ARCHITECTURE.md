# Arquitetura e Performance

Este documento detalha a organização em camadas, o modelo de concorrência, as decisões de resiliência e os fluxos de execução do `emr-collect`.

---

## 1. Arquitetura de Componentes (Clean Architecture)

O pacote segue separação estrita de responsabilidades e dependências acíclicas: a camada de CLI conhece as demais; a camada de orquestração (`collector.py`) coordena as fontes (`sources/*`) e o domínio puro (`derived.py`); validação (`validation.py`), contrato (`schema.py`), relatório (`reporting.py`) e persistência (`storage.py`) operam de forma independente sobre os `TypedDict`s de `models.py`.

```mermaid
flowchart TB
    cli["cli/collect.py<br/>CLI argparse · códigos de saída 0/1/2 · --dump-schema"]

    subgraph core["Orquestração, Qualidade e Saída"]
        col["collector.py<br/>ThreadPoolExecutor fail-fast · join · build_payload"]
        val["validation.py<br/>evaluate_coverage · validate_coverage"]
        sch["schema.py<br/>Draft 2020-12 · dump_schema"]
        rep["reporting.py<br/>diff semântico · movers · Markdown"]
        sto["storage.py<br/>I/O atômico (tempfile + fsync + os.replace)"]
    end

    subgraph domain["Domínio Puro e Infraestrutura"]
        der["derived.py<br/>cálculos FinOps sem duplo arredondamento"]
        mod["models.py<br/>TypedDicts · Literals · SCHEMA_VERSION=4"]
        cfg["config.py<br/>CollectConfig (frozen, slots)"]
        err["errors.py<br/>hierarquia EmrInstancesError"]
        aws["aws.py<br/>AwsClients · retry adaptive · pool=16"]
        http["http.py<br/>requests.Session · retry exponencial"]
    end

    subgraph sources["Adaptadores de Fontes Externas (sources/)"]
        s_emr["emr.py<br/>ListReleaseLabels (NextToken)<br/>ListSupportedInstanceTypes (Marker)"]
        s_ec2["ec2.py<br/>DescribeInstanceTypes/Offerings/AZs"]
        s_pri["pricing.py<br/>EC2 OnDemand · EMR Fee · EBS gp3"]
        s_spo["spot.py<br/>Spot History por AZ · quantis 1-pass · Advisor"]
        s_yrn["yarn.py<br/>Parser Markdown Task configuration"]
    end

    cli --> col & val & sch & rep & sto & aws & s_emr
    col --> s_emr & s_ec2 & s_pri & s_spo & s_yrn & der & http
    val --> mod & cfg & err
    sch --> mod & err
    rep --> mod & val
    sto --> mod & err
    der --> mod
    s_emr & s_ec2 & s_pri & s_spo & s_yrn --> mod & err
    s_spo & s_yrn --> http
```

### Mapa de Responsabilidades

| Módulo | Responsabilidade Única | Dependências Críticas |
| :--- | :--- | :--- |
| `config.py` | `CollectConfig` imutável (`frozen=True, slots=True`) validado em `__post_init__`. | Nenhuma (stdlib) |
| `errors.py` | Hierarquia explícita de exceções de domínio (`EmrInstancesError`). | Nenhuma (stdlib) |
| `models.py` | Contrato JSON v4 (`TypedDict` + `Literal`s estritos + `SCHEMA_VERSION = 4`). | Nenhuma (stdlib) |
| `aws.py` | Criação de `AwsClients(emr, ec2, pricing)` com `mode="adaptive"`, 5 tentativas e `max_pool_connections=16`. | `boto3`, `config` |
| `http.py` | Fábrica de `requests.Session` com `urllib3.Retry` exponencial (429/5xx, `Retry-After`) e `User-Agent`. | `requests`, `urllib3` |
| `sources/emr.py` | Paginação genérica `_paginate_token[T]` (`NextToken` vs `Marker`), filtro GA `^emr-\d+\.\d+\.\d+$`. | `errors` |
| `sources/ec2.py` | Hardware estruturado, ofertas por AZ, `DescribeAvailabilityZones` com fallback e mapas de enums derivados via `typing.get_args` (zero `cast()`). | `models` |
| `sources/pricing.py` | Price List endurecida (`AWS Region`, `OnDemand`, `No License required`, `RunInstances`, `Hrs`, `price > 0`), detecção de ambiguidade e `ebs_gp3_price()`. | `models`, `config` |
| `sources/spot.py` | `DescribeSpotPriceHistory` paralelizado por AZ, `_weighted_quantiles` em passada única, janela 30d + subjanela 7d, ordenação/desempate por `az_id` e Spot Bid Advisor. | `models`, `http`, `errors` |
| `sources/yarn.py` | Parser defensivo do Markdown *Task configuration* rejeitando colunas trocadas, `<= 0`, `NaN` e `Inf`. | `models`, `http`, `errors` |
| `derived.py` | Funções puras para todas as razões, overheads e custos unitários sem duplo arredondamento. | `models` |
| `collector.py` | Orquestração paralela com fail-fast, isolamento de `requests.Session` por worker, join (`build_records`) e envelope (`build_payload`). | `sources/*`, `derived`, `http` |
| `validation.py` | Avaliação exaustiva de todas as regras de cobertura (incluindo bloqueio de lista vazia). | `models`, `config`, `errors` |
| `schema.py` | Carregamento via `importlib.resources`, `dump_schema()` e validação Draft 2020-12. | `jsonschema`, `models`, `errors` |
| `reporting.py` | Comparação semântica (ignorando `generated_at`/`as_of`), cálculo de movers Spot e renderização Markdown. | `models`, `validation` |
| `storage.py` | Persistência atômica pura (`tempfile` + `fsync` + `os.replace`) e leitura de JSON/Markdown. | `models`, `errors` |
| `cli/collect.py` | Parsing de flags, `--dump-schema` offline, orquestração de alto nível e tradução para códigos de saída. | Todas as camadas |

---

## 2. Fluxo de Execução Paralela e Fail-Fast

O maior gargalo histórico da coleta era a paginação sequencial de 30 dias em `DescribeSpotPriceHistory` para a região inteira (~40–90 s). O pipeline atual resolve isso em **dois níveis de paralelismo**:

1. **Fase 1 (~150 ms):** chama `ec2:DescribeAvailabilityZones` para descobrir o mapa autoritativo `{az: az_id}` da região.
2. **Fase 2 (Paralelismo total + fail-fast):** dispara as 9 fontes independentes em `ThreadPoolExecutor`, passando a lista de AZs para `spot_price_history`, que abre **1 stream concorrente por AZ** (3 streams em `sa-east-1`). O monitoramento via `as_completed()` cancela futuros pendentes imediatamente (`shutdown(wait=False, cancel_futures=True)`) na primeira exceção.

```mermaid
sequenceDiagram
    autonumber
    actor CLI as emr-collect (CLI)
    participant Col as collector.py
    participant EC2 as AWS EC2 API
    participant EMR as AWS EMR API
    participant Pri as AWS Price List (us-east-1)
    participant Web as Fontes HTTPS Públicas
    participant Gate as validation + schema
    participant Out as reporting + storage

    CLI->>EMR: latest_release_label() [NextToken]
    EMR-->>CLI: "emr-7.14.0" (GA mais recente)
    CLI->>Col: collect_catalog(clients, release_label, config)

    Col->>EC2: DescribeAvailabilityZones (~150ms)
    EC2-->>Col: {sa-east-1a: sae1-az3, sa-east-1b: sae1-az1, sa-east-1c: sae1-az2}

    par Coleta paralela (ThreadPoolExecutor + as_completed fail-fast)
        Col->>EMR: ListSupportedInstanceTypes [Marker]
        Col->>EC2: DescribeInstanceTypes + DescribeInstanceTypeOfferings
        Col->>EC2: DescribeSpotPriceHistory (3 streams concorrentes, 1 por AZ)
        Col->>Pri: GetProducts (EC2 On-Demand + EMR Fee + EBS gp3)
        Col->>Web: GET Task configuration .md (Session dedicada #1)
        Col->>Web: GET spot-advisor-data.json (Session dedicada #2)
    end

    Col->>Col: az_statistics() [quantis 1-pass + 7d] & build_records() + build_derived()
    Col-->>CLI: CollectionResult (records, az_map, gp3, durations)

    CLI->>Gate: validate_coverage() [avalia TODAS as regras]
    CLI->>Gate: validate_payload() [JSON Schema Draft 2020-12]
    CLI->>Out: diff_payloads(previous, payload)
    alt Mudou semanticamente (ou --skip-if-unchanged ausente)
        CLI->>Out: write_output() [tempfile → fsync → os.replace]
    else Apenas generated_at / as_of mudaram
        CLI->>CLI: Mantém snapshot anterior intocado
    end
    CLI->>Out: render_summary_markdown() → write_summary_markdown()
```

---

## 3. Decisões de Engenharia e Performance

### 3.1. Thread-Safety de HTTP e `boto3`
- **`requests.Session` dedicada por worker:** `requests.Session` não é oficialmente *thread-safe*. Como `emr_yarn_docs` (`docs.aws.amazon.com`) e `spot_advisor` (`spot-bid-advisor.s3.amazonaws.com`) falam com hosts distintos, compartilhar sessão não traz nenhum ganho de *keep-alive*. `_with_http_session()` cria e fecha uma sessão isolada por worker via `with build_http_session(...)`.
- **`boto3` Clients pré-instanciados:** todos os clients são criados na thread principal em `build_clients()` sobre a mesma `boto3.Session()`, evitando a condição de corrida conhecida de `Session.client()` concorrente. `max_pool_connections=16` garante folga de sockets para os workers de EC2 (incluindo os streams paralelos de Spot) e Price List.

### 3.2. Quantis Ponderados em Passada Única (`sources/spot.py`)
Para ~465 tipos × 3 AZs (~1.400 séries temporais por coleta), `_weighted_quantiles(weighted, (0.5, 0.95), total)` ordena os segmentos `(preço, duração_em_segundos)` **uma única vez** e extrai mediana e P95 na mesma varredura linear. A subjanela recente de 7 dias (`mean_7d_usd_hour`, `p95_7d_usd_hour`) reutiliza integralmente os eventos já baixados em memória — **zero chamadas extras à AWS**.

### 3.3. Escrita Atômica (`storage.py`)
`write_output()` grava primeiro em um arquivo oculto `.tmp` no **mesmo diretório** do arquivo alvo (garantindo mesmo *filesystem* para atomicidade POSIX), executa `flush()` + `os.fsync()` e finaliza com `os.replace()`. Em qualquer erro de I/O ou interrupção, o temporário é removido no `finally` e o arquivo anterior nunca fica truncado ou corrompido.

### 3.4. Fonte Única da Verdade (Schema e Enums)
- **JSON Schema:** existe um único arquivo canônico no repositório (`src/emr_instances/schemas/instances.v4.schema.json`), empacotado no *wheel* e lido via `importlib.resources`. A exportação externa ocorre via `emr-collect --dump-schema PATH` (ou `-`), eliminando cópias manuais que podem divergir.
- **Enums de hardware:** `sources/ec2.py` constrói seus dicionários de validação O(1) diretamente com `typing.get_args()` sobre `Architecture`, `Hypervisor`, `SupportLevel` e `DiskMediaType` de `models.py`, eliminando duplicação e `typing.cast()`.

---

## 4. Resiliência e Taxonomia de Erros (`errors.py`)

```mermaid
flowchart TD
    err["Exceção capturada em cli/collect.py"]
    err -->|"ValueError<br/>(CollectConfig inválido)"| ex2["exit 2 · Erro de configuração"]
    err -->|"EmrInstancesError"| dom["Erro de domínio previsto"]
    err -->|"ClientError / BotoCoreError"| aws["exit 1 · Erro de API AWS"]
    err -->|"Exception"| unx["exit 1 · Log com stacktrace"]

    dom --> rnf["ReleaseNotFoundError<br/>(nenhum release GA emr-X.Y.Z)"]
    dom --> sfe["SourceFetchError<br/>(HTTPS falhou após 3 retries)"]
    dom --> sfm["SourceFormatError<br/>(HTML/MD ou JSON público mudou)"]
    dom --> cov["CoverageError(.violations)<br/>(coleta vazia ou taxa > limite)"]
    dom --> sch["SchemaValidationError<br/>(payload viola Draft 2020-12)"]
    dom --> sto["StorageError<br/>(falha de leitura/escrita atômica)"]

    rnf & sfe & sfm & cov & sch & sto --> ex1["exit 1 · Nada é sobrescrito"]
```

Separar `SourceFetchError` (rede/HTTP) de `SourceFormatError` (mudança de layout) e de `CoverageError` (ausência estatística após coleta) garante diagnóstico preciso imediato no log e no `$GITHUB_STEP_SUMMARY`.
