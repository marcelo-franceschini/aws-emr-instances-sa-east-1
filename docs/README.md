# Documentação Técnica — `aws-emr-instances-sa-east-1`

Bem-vindo à central de documentação do catálogo diário de instâncias suportadas pelo Amazon EMR (**Schema v4**). Cada guia abaixo foi desenhado para um perfil específico, sem duplicação desnecessária.

## Mapa de Navegação por Perfil

```mermaid
flowchart LR
    start["Qual é o seu objetivo?"]
    start -->|"Filtrar instâncias ou<br/>instruir um LLM"| jq["JQ_GUIDE.md<br/>(receitas prontas + caminhos)"]
    start -->|"Entender métricas FinOps,<br/>YARN, Spot e Schema v4"| dom["DOMAIN_AND_SCHEMA.md<br/>(modelo ER + fórmulas)"]
    start -->|"Entender código, threads,<br/>módulos e performance"| arch["ARCHITECTURE.md<br/>(diagramas + pipeline)"]
    start -->|"Configurar OIDC, IAM,<br/>multi-região ou investigar falha"| ops["OPERATIONS.md<br/>(CLI + CI/CD + runbook)"]
    start -->|"Contribuir, rodar testes<br/>ou evoluir o schema"| qa["QUALITY_AND_TESTING.md<br/>(pirâmide + mypy/ruff)"]
    start -->|"Auditar o histórico<br/>da refatoração v3 → v4"| chg["CHANGELOG_REFACTORING.md<br/>(rastreabilidade completa)"]
```

## Índice Completo

| Documento | Público-alvo | O que você encontra |
| :--- | :--- | :--- |
| **[`JQ_GUIDE.md`](JQ_GUIDE.md)** | Engenheiros de Dados, FinOps e LLMs | Referência compacta (também publicada na branch `data`), prompt-modelo para LLMs, mapa de caminhos, armadilhas de `jq` e 9 receitas canônicas executadas e validadas no CI. |
| **[`DOMAIN_AND_SCHEMA.md`](DOMAIN_AND_SCHEMA.md)** | Arquitetos EMR, Spark e FinOps | Diagrama ER completo do Schema v4, precedência de fontes, 3 camadas de memória (Hardware/EMR/YARN), Graviton vs x86 por core físico, ponderação temporal de Spot (30d + 7d), spread entre AZs, NVMe vs EBS `gp3` e tabela de todas as fórmulas de `derived`. |
| **[`ARCHITECTURE.md`](ARCHITECTURE.md)** | Engenheiros de Software | Diagramas de componentes e sequência do pipeline paralelo, particionamento de `DescribeSpotPriceHistory` por AZ, fail-fast, isolamento de `requests.Session` por worker, escrita atômica e taxonomia de exceções. |
| **[`OPERATIONS.md`](OPERATIONS.md)** | DevOps, SRE e FinOps | Diagrama de sequência da federação AWS OIDC, política IAM mínima com comandos AWS CLI, referência completa do CLI `emr-collect`, coleta multi-região, controles de supply chain e fluxograma de runbook de incidentes. |
| **[`QUALITY_AND_TESTING.md`](QUALITY_AND_TESTING.md)** | Contribuidores | Diagrama do pipeline de CI, pirâmide de 6 camadas de testes (unitários, `botocore.stub.Stubber`, Hypothesis, Draft 2020-12, receitas `jq`, CLI), configuração `mypy --strict`/Ruff e checklist para evoluir o schema. |
| **[`CHANGELOG_REFACTORING.md`](CHANGELOG_REFACTORING.md)** | Revisores e Auditores | Rastreabilidade completa de cada bug corrigido, evolução de domínio, ganho de performance e endurecimento operacional da v3 para a v4. |

## Artefatos Publicados na Branch `data`

| Artefato | URL direta (`raw.githubusercontent.com`) | Uso |
| :--- | :--- | :--- |
| **Catálogo JSON (`sa-east-1`)** | `.../data/instances_sa-east-1.json` | Entrada principal para `jq` e análises FinOps |
| **JSON Schema Draft 2020-12** | `.../data/instances.schema.json` | Validação automatizada e referência formal de tipos |
| **Guia Rápido `jq`** | `.../data/JQ_GUIDE.md` | Contexto enxuto para humanos e LLMs gerarem filtros `jq` |
