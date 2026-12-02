# Operação, Segurança, CI/CD e Runbook

Este documento cobre a operação local e automatizada do `emr-collect`, a federação AWS via GitHub OIDC, a política IAM mínima, a coleta multi-região e o fluxograma de resposta a incidentes.

---

## 1. Referência Completa do CLI `emr-collect`

```bash
uv run emr-collect [opções]
```

### Flags Disponíveis

| Flag | Padrão | Descrição |
| :--- | :--- | :--- |
| `--region REGION` | `sa-east-1` | Região AWS coletada (ex.: `us-east-1` para arbitragem de custo). |
| `--release-label LABEL` | GA mais recente | Release explícito do EMR (ex.: `emr-7.14.0`). |
| `--output PATH` | `instances_<region>.json` | Caminho de saída (gravação atômica via `tempfile` + `fsync` + `os.replace`). |
| `--spot-days N` | `30` | Janela do histórico spot em dias (inteiro >= 1). |
| `--compare-with PATH` | — | Snapshot anterior para calcular diff semântico e Top 10 movers de preço. |
| `--skip-if-unchanged` | `false` | Não grava `--output` se só `generated_at` e `pricing.as_of` mudaram. |
| `--summary-markdown PATH` | — | Anexa relatório operacional Markdown (compatível com `$GITHUB_STEP_SUMMARY`). |
| `--dump-schema PATH` | — | Exporta o JSON Schema v4 canônico para `PATH` (ou `-` para stdout) **sem chamar a AWS** e encerra. |
| `--no-validate-schema` | `false` | Desativa o gate Draft 2020-12 (habilitado por padrão). |
| `--log-level LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING` ou `ERROR`. |

### Receitas de Linha de Comando

```bash
# 1. Coleta padrão em sa-east-1 (usa o release GA mais recente)
AWS_PROFILE=sa-east-1 uv run emr-collect

# 2. Coleta em outra região para comparação de TCO
AWS_PROFILE=sa-east-1 uv run emr-collect --region us-east-1

# 3. Coleta incremental com diff semântico e resumo em Markdown
AWS_PROFILE=sa-east-1 uv run emr-collect \
  --compare-with instances_sa-east-1.prev.json \
  --skip-if-unchanged \
  --summary-markdown /tmp/summary.md

# 4. Exportar o JSON Schema v4 canônico offline (sem credenciais AWS)
uv run emr-collect --dump-schema instances.schema.json
uv run emr-collect --dump-schema - | jq '.title, .properties.schema_version'
```

### Códigos de Saída

| Código | Significado | Efeito no arquivo `--output` |
| :---: | :--- | :--- |
| `0` | Coleta aprovada nos gates de cobertura e Schema v4 (ou `--dump-schema` concluído). | Gravado atomicamente (ou mantido se `--skip-if-unchanged` sem mudança). |
| `1` | Erro previsto (`EmrInstancesError`), erro AWS (`ClientError`/`BotoCoreError`) ou erro inesperado. | **Nada é criado nem sobrescrito.** |
| `2` | Argumento de CLI inválido ou `CollectConfig` fora das invariantes (ex.: `--spot-days 0`). | **Nada é criado nem sobrescrito.** |

---

## 2. Fluxo de Autenticação OIDC e Publicação Segura (`daily.yml`)

O workflow diário não armazena credenciais AWS estáticas no GitHub. Ele troca um token JWT efêmero emitido pelo GitHub por credenciais STS temporárias e só libera o `GH_TOKEN` de escrita no passo final de publicação:

```mermaid
sequenceDiagram
    autonumber
    participant Cron as GitHub Actions<br/>(cron 09:00 UTC / dispatch)
    participant OIDC as GitHub OIDC Provider
    participant STS as AWS STS / IAM Role
    participant AWS as APIs AWS (read-only)
    participant Data as Branch data (Git)

    Cron->>Cron: Checkout (persist-credentials: false)
    Cron->>OIDC: Solicita JWT (sub: repo:.../refs/heads/master)
    OIDC-->>Cron: JWT assinado de curta duração
    Cron->>STS: AssumeRoleWithWebIdentity (AWS_ROLE_ARN)
    STS-->>Cron: Credenciais temporárias STS (somente leitura)

    Cron->>Data: git fetch data (com GH_TOKEN; compatível com forks privados)
    Cron->>Cron: emr-collect --dump-schema instances.schema.json
    loop Para cada região em TARGET_REGIONS (padrão: sa-east-1)
        Cron->>AWS: Coleta paralela (Spot por AZ + EC2 + EMR + Price List)
        AWS-->>Cron: Dados brutos
        Cron->>Cron: validate_coverage + validate_payload (Schema v4) + diff semântico
    end
    Cron->>Cron: Escreve painel em $GITHUB_STEP_SUMMARY (Spot + mudanças estruturais)

    Cron->>Data: Sincroniza instances_*.json (se mudou) + instances.schema.json + JQ_GUIDE.md
    alt git diff --cached tem alterações
        Cron->>Data: Commit & Push na branch data
    else Sem alterações em nenhum artefato
        Cron->>Cron: Encerra com sucesso sem commit vazio
    end
    alt Execução falhou
        Cron->>Data: Abre ou comenta Issue única (label collection-failure)
    else Recuperou após falha anterior
        Cron->>Data: Fecha Issue aberta automaticamente
    end
```

---

## 3. Política IAM Mínima e Setup AWS OIDC

### 3.1. Política IAM (7 Ações Somente Leitura)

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

> **Compatibilidade retroativa:** `ec2:DescribeAvailabilityZones` desacopla os `az_id` canônicos do histórico spot e ativa o particionamento paralelo por AZ. Caso uma conta antiga ainda não conceda essa permissão, `sources/ec2.py` captura `UnauthorizedOperation`/`AccessDenied`, registra aviso e faz fallback transparente para varredura regional única.

### 3.2. Trust Policy da IAM Role (Restrita à Branch `master`)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "repo:marcelo-franceschini/aws-emr-instances-sa-east-1:ref:refs/heads/master"
        }
      }
    }
  ]
}
```

### 3.3. Passo a Passo de Configuração

1. **Criar o OIDC Identity Provider no IAM** (caso ainda não exista na conta):
   - Provider URL: `https://token.actions.githubusercontent.com`
   - Audience: `sts.amazonaws.com`
2. **Criar a IAM Role** (ex.: `github-emr-instances-collector`) anexando a política read-only (3.1) e a Trust Policy (3.2).
3. **Configurar o secret no GitHub** (*Settings → Secrets and variables → Actions*):
   - Cadastre `AWS_ROLE_ARN` = `arn:aws:iam::<ACCOUNT_ID>:role/github-emr-instances-collector`.
   - Remova eventuais secrets antigos (`AWS_ACCESS_KEY_ID` e `AWS_SECRET_ACCESS_KEY`).
4. **Disparar manualmente para testar:** *Actions → EMR instances (sa-east-1) → Run workflow*.
   - Para coletar São Paulo + N. Virginia juntas (arbitragem multi-região), informe `regions = sa-east-1,us-east-1`.

### 3.4. Traduzir `az_id` na Sua Conta AWS

Para descobrir qual nome de AZ (`sa-east-1a/b/c`) na sua conta corresponde a cada `az_id` (`sae1-az1/2/3`) do catálogo:

```bash
aws ec2 describe-availability-zones \
  --region sa-east-1 \
  --query 'AvailabilityZones[].[ZoneId, ZoneName]' \
  --output table
```

---

## 4. Controles de Segurança e Supply Chain

| Controle | Implementação |
| :--- | :--- |
| **Zero segredos estáticos AWS** | Federação GitHub OIDC (`id-token: write` + `AWS_ROLE_ARN`), credenciais STS efêmeras. |
| **Isolamento de `GH_TOKEN`** | `persist-credentials: false` no `actions/checkout`; `GH_TOKEN` injetado apenas nos passos Git necessários. |
| **Fixação por SHA completo** | Todas as GitHub Actions em `ci.yml` e `daily.yml` fixadas por commit SHA de 40 caracteres. |
| **Dependências travadas** | `uv sync --frozen` no CI e no workflow diário sobre `uv.lock`. |
| **Atualizações contínuas** | `.github/dependabot.yml` atualiza `github-actions` e `uv` semanalmente. |
| **Concorrência segura** | `ci.yml` cancela runs obsoletos por PR (nunca em `master`); `daily.yml` serializa publicações na branch `data`. |
| **Monitoramento ativo de falhas** | Em erro no `daily.yml`, uma Issue única (`collection-failure`) é aberta/comentada automaticamente e fechada na próxima execução verde. |

---

## 5. Runbook de Incidentes

Quando o workflow diário falhar, a branch `data` permanece intacta com o último snapshot íntegro. Use o fluxograma abaixo para diagnosticar a causa raiz a partir do log da Action:

```mermaid
flowchart TD
    fail["Workflow daily.yml falhou (exit 1)"] --> check{"Qual exceção apareceu no log?"}

    check -->|"SourceFetchError"| f1["Queda/bloqueio HTTPS após 3 retries<br/>(docs.aws.amazon.com ou S3 Advisor)"]
    f1 --> a1["Reexecutar via workflow_dispatch;<br/>verificar disponibilidade das URLs públicas"]

    check -->|"SourceFormatError"| f2["Layout da página Task configuration<br/>ou estrutura de spot-advisor-data.json mudou"]
    f2 --> a2["Baixar documento bruto e ajustar parser<br/>em sources/yarn.py ou sources/spot.py"]

    check -->|"CoverageError"| f3["Coleta vazia ou taxa de ausências > limite"]
    f3 --> a3["Ler TODAS as violações listadas em .violations;<br/>checar filtros da Price List ou novas famílias AWS"]

    check -->|"SchemaValidationError"| f4["Payload violou JSON Schema Draft 2020-12<br/>(ex.: novo valor de enum da AWS)"]
    f4 --> a4["Atualizar Literal em models.py e<br/>src/emr_instances/schemas/instances.v4.schema.json"]

    check -->|"ReleaseNotFoundError"| f5["ListReleaseLabels não retornou emr-X.Y.Z"]
    f5 --> a5["Validar região/credenciais ou passar<br/>--release-label manualmente"]

    check -->|"ClientError / STS"| f6["Permissão IAM, Trust Policy OIDC<br/>ou throttling severo"]
    f6 --> a6["Conferir AWS_ROLE_ARN, Trust Policy (master)<br/>e as 7 ações da política read-only"]
```
