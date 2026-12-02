# Registro Técnico da Refatoração (v3 → v4)

Este documento rastreia todas as melhorias técnicas e de domínio aplicadas ao repositório.

## 1. Bugs Latentes, Edge Cases e Corretude

| Item | Correção aplicada | Arquivos |
| :--- | :--- | :--- |
| Coleta vazia aprovada silenciosamente | `validate_coverage([])` agora falha com `CoverageError` via `CollectConfig.min_instance_count` (padrão `1`). | `validation.py`, `config.py`, `tests/test_validation.py` |
| `on_demand_prices()` vulnerável a `$0.00`, Local Zones e sobrescrita silenciosa | Filtros endurecidos (`locationType=AWS Region`, `marketoption=OnDemand`, `licenseModel=No License required`, `operation=RunInstances`), validação `unit=Hrs` e `price > 0`, e detecção de ambiguidade por tipo. | `sources/pricing.py`, `tests/sources/test_pricing.py` |
| `git diff --cached --quiet` morto em `daily.yml` e falha em forks privados | Comparação semântica `payloads_semantically_equal()` ignorando `generated_at`/`as_of` (`--compare-with` + `--skip-if-unchanged`) e autenticação com `GH_TOKEN` no `git fetch` de `origin/data`. | `reporting.py`, `cli/collect.py`, `.github/workflows/daily.yml` |
| Desempate de `cheapest_current()` e ordenação de `spot_by_az` por `az` local | Desempate e ordenação agora usam `az_id` canônico (fallback para `az`), garantindo determinismo entre contas AWS. | `sources/spot.py`, `tests/sources/test_spot.py` |
| Edge cases em `_window_stats()` | `price_changes` restrito à janela; `min <= current <= max` preservado com evento em `now`; tratamento de *clock skew* futuro, lista vazia e empate de timestamp. | `sources/spot.py`, `tests/sources/test_spot.py` |
| `latest_release_label()` vulnerável a pré-releases, lista vazia e paginação `Marker` vs `NextToken` | Regex estrito GA `^emr-(\d+)\.(\d+)\.(\d+)$`, `ReleaseNotFoundError` e correção da paginação para `NextToken` (bug real revelado por `mypy --strict` + `Stubber`). | `sources/emr.py`, `errors.py`, `tests/sources/test_emr.py` |
| Números `<= 0`/`NaN`/`Inf` em `yarn.py` e falso teste UTF-8 em `test_storage.py` | Validação `math.isfinite(parsed) and parsed > 0` em `_megabytes`; `_payload()` de `test_storage.py` testa acentos reais. | `sources/yarn.py`, `tests/sources/test_yarn.py`, `tests/test_storage.py` |

## 2. Evolução do Objetivo e Domínio EMR/FinOps (Schema v4)

| Item | Melhoria aplicada | Arquivos |
| :--- | :--- | :--- |
| Comparação justa Graviton vs x86 (chaves dedicadas) | `static.smt_enabled` e métricas por core físico em `derived`: `yarn_memory_gb_per_core`, `total_spot_usd_per_core_hour`, `total_spot_p95_usd_per_core_hour`, `total_on_demand_usd_per_core_hour`. | `models.py`, `sources/ec2.py`, `derived.py` |
| Orçamento estável com Spot P95 e normalização On-Demand | `total_spot_p95_usd_per_{vcpu,core,yarn_gb,normalization_unit}_hour` e `total_on_demand_usd_per_normalization_unit_hour`. | `models.py`, `derived.py` |
| Tendência recente de Spot (7d vs 30d) a custo zero de API | `spot_by_az[].mean_7d_usd_hour`, `spot_by_az[].p95_7d_usd_hour` e `derived.spot_trend_7d_vs_30d_ratio`. | `models.py`, `sources/spot.py`, `derived.py` |
| Spread de preço Spot entre AZs | `derived.spot_az_spread_percent` mede dispersão percentual entre AZ mais cara e mais barata para decisões de *Instance Fleets*. | `models.py`, `derived.py` |
| Shuffle NVMe local vs EBS `gp3` e overhead SO/EMR | `storage.local_nvme_ssd`, `derived.local_disk_gb_per_yarn_gb`, `derived.os_emr_memory_overhead_gb` e `ebs_gp3_usd_per_gb_month` no envelope. | `models.py`, `sources/ec2.py`, `sources/pricing.py`, `derived.py` |
| Suporte a Instance Fleets e metadados EMR | `static.instance_family`, `emr_ebs_storage_only`, `emr_is_64_bits_only` e AZs pareadas (`[{az, az_id}]`). | `models.py`, `collector.py` |
| Guia compacto `jq` para humanos e LLMs validado no CI | Mantido arquivo JSON único autocontido; criado `docs/JQ_GUIDE.md` publicado na branch `data` junto do schema e validado em `tests/test_jq_recipes.py`. | `docs/JQ_GUIDE.md`, `tests/test_jq_recipes.py`, `.github/workflows/daily.yml` |
| Coleta multi-região opcional | `--region` e `--spot-days` no CLI; input `regions` separado por vírgula em `daily.yml` (ex.: `sa-east-1,us-east-1`) para arbitragem com `jq --slurpfile`. | `config.py`, `cli/collect.py`, `.github/workflows/daily.yml` |

## 3. Arquitetura, Performance e Clean Code

- **Paralelismo em dois níveis + fail-fast:** `collector.collect_sources()` busca `ec2:DescribeAvailabilityZones` primeiro (~150ms), particiona `DescribeSpotPriceHistory` em streams concorrentes **por AZ** (cortando o principal gargalo em ~3x) e executa todas as demais fontes em paralelo via `ThreadPoolExecutor` + `as_completed` com cancelamento imediato (`shutdown(wait=False, cancel_futures=True)`).
- **Quantis em passada única:** `_weighted_quantiles()` ordena os segmentos uma única vez para extrair mediana e P95 simultaneamente.
- **Thread-safety HTTP real:** `_with_http_session()` isola uma `requests.Session` dedicada por worker HTTP, eliminando compartilhamento entre threads.
- **Separação Clean Architecture (`storage.py` vs `reporting.py`):** `storage.py` faz apenas I/O atômico em disco sem acoplamento com `validation.py`; `reporting.py` concentra diff semântico, movers e resumo Markdown.
- **Fonte única da verdade (Schema e Enums):** eliminado o espelho duplicado `/schemas/v4/instances.schema.json` em favor de `src/emr_instances/schemas/instances.v4.schema.json` + `emr-collect --dump-schema`; em `sources/ec2.py`, mapas de validação são derivados diretamente dos `Literal` de `models.py` via `typing.get_args` (zero `cast()` e zero duplicação).
- **Injeção de configuração e validação completa:** `CollectConfig`, `CollectedSources`, `CollectionResult`, `validation.py` avaliando todas as regras antes de levantar `CoverageError(violations=...)`, `mypy --strict`, Ruff expandido, `py.typed` e `__all__`.

## 4. Testes, CI/CD e Segurança

- Testes puros em `test_derived.py`, `test_storage.py`, `test_reporting.py`; contrato AWS via `botocore.stub.Stubber`; property-based com Hypothesis (30d + 7d + `observed_days`); validação Draft 2020-12 em runtime, testes e no exemplo JSON do `README.md`; validação estática e execução real das 9 receitas `jq` (`docs/JQ_GUIDE.md`) + filtros do `README.md` (`REQUIRE_JQ=1` no CI); `uv build --wheel` verificando empacotamento de `py.typed` e `instances.v4.schema.json`; `pytest-cov` com branch coverage >= 90%.
- `daily.yml` migrado para **AWS OIDC**, compatível com forks privados, suporte multi-região opcional, exportação via `--dump-schema`, sincronização contínua de `instances.schema.json` e `JQ_GUIDE.md` mesmo quando o JSON não muda, painel em `$GITHUB_STEP_SUMMARY` (Spot + mudanças estruturais de On-Demand, taxa EMR, EBS `gp3` e faixa de interrupção) e abertura/fechamento automático de Issue única (`collection-failure`) em caso de falha/recuperação.
- Endurecimentos adicionais: `family_generation`, `instance_size`, `observed_days`, `total_*_usd_per_memory_gb_hour` (rankings FinOps mesmo sem tabela YARN), exclusão de tipos `supports_spot == false` no gate de cobertura Spot, rejeição de booleanos no parser do Spot Bid Advisor e criação automática de diretórios pai em `--output`, `--summary-markdown` e `--dump-schema`.
- SHA pinning em `ci.yml` e `daily.yml`, `concurrency` por ref em `ci.yml`, `.github/dependabot.yml` semanal e `LICENSE` (MIT).
