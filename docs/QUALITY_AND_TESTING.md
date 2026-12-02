# Qualidade, Testes e Análise Estática

A suíte de qualidade é **100% determinística e offline** (nenhuma chamada real à AWS ou à internet) e combina análise estática rigorosa com **seis camadas complementares de teste**, exigidas em todo Pull Request e push na `master`.

---

## 1. Pipeline de CI e Pirâmide de Qualidade

```mermaid
flowchart TB
    commit(["Push ou Pull Request"]) --> sync["uv sync --frozen --dev<br/>(lockfile determinístico)"]

    subgraph static["Portão 1 — Análise Estática"]
        ruff_lint["ruff check .<br/>14 famílias de regras (incl. Bandit S, PERF, G, ARG)"]
        ruff_fmt["ruff format --check .<br/>formatação canônica"]
        mypy["mypy . (strict = true)<br/>sem ignore_missing_imports global"]
    end

    subgraph pyramid["Portão 2 — Pirâmide de Testes (6 Camadas)"]
        L1["Camada 1 — Unitários puros<br/>derived, validation, storage, reporting, config, http, aws"]
        L2["Camada 2 — Contrato AWS (botocore Stubber)<br/>emr, ec2, pricing, spot contra schemas oficiais"]
        L3["Camada 3 — Property-Based (Hypothesis)<br/>invariantes matemáticas de janela 30d + 7d"]
        L4["Camada 4 — Contrato JSON Schema v4<br/>Draft 2020-12 + dump_schema + payload completo"]
        L5["Camada 5 — Receitas jq (REQUIRE_JQ=1)<br/>validação estática de caminhos + execução em jq real"]
        L6["Camada 6 — Smoke E2E do CLI<br/>fluxo paralelo, diff, --skip-if-unchanged, exits 0/1/2"]
    end

    cov{"Cobertura de linhas<br/>+ branches >= 90%?"}
    pass(["CI Verde"])
    fail(["Build Bloqueado"])

    sync --> static
    ruff_lint --> L1
    ruff_fmt --> L1
    mypy --> L1
    L1 --> L2 --> L3 --> L4 --> L5 --> L6 --> cov
    cov -->|"Sim"| pass
    cov -->|"Não"| fail
```

---

## 2. Matriz de Cobertura por Módulo de Teste

| Camada | Módulos de teste | O que valida | Classe de bug que previne |
| :-: | :--- | :--- | :--- |
| **1 — Unitários puros** | `test_derived.py`, `test_validation.py`, `test_config_http.py`, `test_aws.py`, `test_storage.py`, `test_reporting.py` | Fórmulas FinOps sem duplo arredondamento, todas as regras de cobertura, retry HTTP, escrita atômica (`tempfile + fsync + os.replace`), UTF-8 real (`ensure_ascii=False`), diff semântico e Markdown | Divisão por zero, arredondamento em cascata, corrupção de JSON em crash, falha silenciosa em coleta vazia, falso diff por timestamp |
| **2 — Contrato AWS** | `sources/test_emr.py`, `test_ec2.py`, `test_pricing.py`, `test_spot.py`, `test_yarn.py` | Chamadas `emr`, `ec2` e `pricing` contra `botocore.stub.Stubber` + parser HTML/JSON das fontes públicas | Regressões reais de API AWS que `MagicMock` oculta (ex.: paginação `NextToken` vs `Marker`, filtro `AvailabilityZone`, estrutura de oferta do Price List) |
| **3 — Property-Based** | `sources/test_spot.py` (Hypothesis) | Dezenas de séries temporais aleatórias em `_window_stats` (30d + subjanela 7d) | Quebra de invariantes estatísticas (`min <= mean <= max`, `min <= median <= p95 <= max`, `stddev >= 0`, invariância por translação temporal) |
| **4 — Contrato Schema** | `test_schema.py` | Meta-schema Draft 2020-12 de `src/emr_instances/schemas/instances.v4.schema.json`, `dump_schema()`, `validate_payload()` e o exemplo JSON do `README.md` | Divergência entre `models.py`, o JSON Schema público e o exemplo no `README.md`, chaves extras ou tipos inválidos |
| **5 — Documentação Viva** | `test_jq_recipes.py` | Extrai todos os blocos ```` ```jq ```` de `docs/JQ_GUIDE.md` e os filtros do `README.md`, verifica 100% dos caminhos no Schema v4 e executa no `jq` real | Exemplos de documentação desatualizados, typos em nomes de campo, armadilhas de `null <= N` |
| **6 — Smoke E2E & Empacotamento** | `cli/test_collect.py`, `test_collector.py`, `ci.yml` (`uv build`) | Execução completa do CLI (`--dump-schema`, coleta paralela, diff estrutural, `--skip-if-unchanged`) + inspeção do `.whl` (`instances.v4.schema.json` e `py.typed`) | Erros de integração entre camadas, race conditions, regressão nos códigos `0`/`1`/`2` e schema ausente no wheel distribuído |

---

## 3. Regras de Análise Estática (`pyproject.toml`)

| Ferramenta | Configuração ativa | Objetivo |
| :--- | :--- | :--- |
| **`mypy`** | `strict = true`, `warn_unused_ignores = true`, `warn_redundant_casts = true`, `warn_unreachable = true`, `no_implicit_reexport = true` (sem `ignore_missing_imports = true` global) | Tipagem exata ponta a ponta com `boto3-stubs` (`emr`, `ec2`, `pricing`) e zero `cast()` desnecessário |
| **`ruff check`** | `E`, `F`, `W`, `I`, `UP`, `B`, `SIM`, `C4`, `PT`, `RUF`, `PERF`, `S` (Bandit), `G` (logging lazy), `ARG` | Detecção de código morto, vulnerabilidades comuns, alocações ineficientes e estilo idiomático Python 3.12 |
| **`ruff format`** | Formatação padrão Ruff (linha 88 chars) | Diffs limpos e zero discussão estilística |
| **`pytest-cov`** | `branch = true`, `--cov-fail-under=90` | Garante cobertura não só de linhas, mas também de caminhos condicionais (`if`/`else`) |
| **PEP 561** | `src/emr_instances/py.typed` + `__all__` explícito | Exportação correta de tipos para consumidores que importem o pacote |

---

## 4. Comandos do Dia a Dia (Desenvolvimento)

```bash
# Instalar todas as dependências de desenvolvimento (lockfile congelado)
uv sync --frozen --dev

# Checagem completa idêntica ao CI
uv run ruff format --check .
uv run ruff check .
uv run mypy .
REQUIRE_JQ=1 uv run pytest --cov=emr_instances --cov-report=term-missing --cov-fail-under=90

# Corrigir formatação e imports automaticamente
uv run ruff check --fix .
uv run ruff format .

# Rodar apenas uma camada específica de testes
uv run pytest tests/test_derived.py
uv run pytest tests/sources/test_spot.py -v
uv run pytest tests/test_jq_recipes.py -v

# Verificar empacotamento do wheel (garante inclusão do Schema v4 e py.typed)
uv build
```

> **Dica local sem `jq` instalado:** se o binário `jq` não estiver no `PATH` da sua máquina, rode `uv run pytest` sem `REQUIRE_JQ=1` (a validação estática de caminhos continua rodando; no CI em `ubuntu-latest`, `REQUIRE_JQ=1` torna a execução real obrigatória).

---

## 5. Checklist para Evoluir o Schema com Segurança

Ao adicionar ou alterar um campo no catálogo JSON:

1. **Atualize `src/emr_instances/models.py`** (`TypedDict` ou `Literal`) e, se for enum validado, derive via `typing.get_args(...)`.
2. **Atualize o schema canônico** em `src/emr_instances/schemas/instances.v4.schema.json` (se houver breaking change — renomeação, remoção ou mudança de tipo — incremente `SCHEMA_VERSION` e crie o arquivo `instances.v<N>.schema.json`).
3. **Atualize `collector.py` / `derived.py`** garantindo que nenhuma chave seja omitida (ausência = `null` ou `[]`).
4. **Atualize testes e documentação viva:**
   - `tests/test_derived.py`, `tests/test_schema.py` e fixtures em `tests/test_jq_recipes.py` / `tests/cli/test_collect.py`;
   - `docs/DOMAIN_AND_SCHEMA.md` (diagrama ER e fórmulas), `docs/JQ_GUIDE.md` (mapa de caminhos e receitas) e o exemplo no `README.md`.
5. **Execute a bateria completa do CI** (`ruff`, `mypy`, `pytest --cov-fail-under=90`, `REQUIRE_JQ=1`).
