"""CLI `emr-collect`: gera e valida o catálogo JSON de instâncias EMR."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError

from emr_instances.aws import build_clients
from emr_instances.collector import build_payload, collect_catalog
from emr_instances.config import (
    REGION,
    SPOT_HISTORY_DAYS,
    CollectConfig,
    default_output_file,
)
from emr_instances.errors import EmrInstancesError
from emr_instances.reporting import diff_payloads, render_summary_markdown
from emr_instances.schema import dump_schema, schema_text, validate_payload
from emr_instances.sources.emr import latest_release_label
from emr_instances.storage import read_payload, write_output, write_summary_markdown
from emr_instances.validation import validate_coverage

__all__ = ["build_parser", "main"]

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    """Constrói o parser de linha de comando do `emr-collect`."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--region",
        default=REGION,
        help=f"Região AWS a coletar (padrão: {REGION}).",
    )
    parser.add_argument(
        "--release-label",
        help="Release label do EMR (ex.: emr-7.14.0). "
        "Se omitido, usa o release GA mais recente disponível.",
    )
    parser.add_argument(
        "--output",
        help="Arquivo JSON de saída (padrão: instances_<region>.json).",
    )
    parser.add_argument(
        "--spot-days",
        type=int,
        default=SPOT_HISTORY_DAYS,
        help=f"Janela do histórico spot em dias (padrão: {SPOT_HISTORY_DAYS}).",
    )
    parser.add_argument(
        "--compare-with",
        help="Snapshot JSON anterior para calcular diff e detectar mudança semântica.",
    )
    parser.add_argument(
        "--skip-if-unchanged",
        action="store_true",
        help="Não sobrescreve `--output` se não houver mudança semântica em relação "
        "a `--compare-with` (ignora `generated_at` e `pricing.as_of`).",
    )
    parser.add_argument(
        "--summary-markdown",
        help="Caminho para gravar o resumo operacional em Markdown "
        "(ex.: $GITHUB_STEP_SUMMARY).",
    )
    parser.add_argument(
        "--dump-schema",
        metavar="PATH",
        help="Exporta o JSON Schema v4 canônico para PATH (ou '-' para stdout) "
        "sem chamar a AWS e encerra.",
    )
    parser.add_argument(
        "--no-validate-schema",
        action="store_true",
        help="Desativa a validação do payload contra o JSON Schema v4 antes de gravar.",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=("DEBUG", "INFO", "WARNING", "ERROR"),
        help="Nível de verbosidade dos logs (padrão: INFO).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    if args.dump_schema is not None:
        try:
            if args.dump_schema == "-":
                sys.stdout.write(schema_text())
                if not schema_text().endswith("\n"):
                    sys.stdout.write("\n")
            else:
                dump_schema(args.dump_schema)
            return
        except EmrInstancesError as exc:
            logger.error("%s", exc)
            sys.exit(1)

    output_path = args.output or default_output_file(args.region)

    try:
        config = CollectConfig(
            region=args.region,
            spot_history_days=args.spot_days,
        )
        clients = build_clients(config)
        release_label = args.release_label or latest_release_label(clients.emr)
        collection = collect_catalog(clients, release_label, config=config)
        report = validate_coverage(collection.records, config=config)
        payload = build_payload(
            release_label,
            collection.records,
            region=config.region,
            az_map=collection.az_map,
            ebs_gp3_usd_per_gb_month=collection.ebs_gp3_usd_per_gb_month,
        )
        if not args.no_validate_schema:
            validate_payload(payload)

        previous = None
        if args.compare_with and Path(args.compare_with).exists():
            previous = read_payload(args.compare_with)
        diff = diff_payloads(previous, payload) if args.compare_with else None

        written = True
        if (
            args.skip_if_unchanged
            and diff is not None
            and not diff.semantically_changed
        ):
            written = False
            logger.info(
                "Sem mudança semântica em relação a %s — gravação ignorada.",
                args.compare_with,
            )
        else:
            write_output(payload, output_path)

        if args.summary_markdown:
            summary = render_summary_markdown(
                payload,
                report,
                diff=diff,
                durations_seconds=collection.durations_seconds,
                written=written,
            )
            write_summary_markdown(summary, args.summary_markdown)
    except ValueError as exc:
        logger.error("Configuração inválida: %s", exc)
        sys.exit(2)
    except EmrInstancesError as exc:
        logger.error("%s", exc)
        sys.exit(1)
    except (ClientError, BotoCoreError) as exc:
        logger.error("Erro ao chamar API AWS: %s", exc)
        sys.exit(1)
    except Exception as exc:
        logger.exception("Erro inesperado: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
