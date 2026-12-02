"""Catálogo de instâncias suportadas pelo Amazon EMR (Schema v4)."""

from __future__ import annotations

from emr_instances.aws import AwsClients, build_clients
from emr_instances.collector import (
    CollectedSources,
    CollectionResult,
    build_payload,
    build_records,
    collect_catalog,
    collect_records,
)
from emr_instances.config import CollectConfig
from emr_instances.errors import (
    CoverageError,
    EmrInstancesError,
    ReleaseNotFoundError,
    SchemaValidationError,
    SourceFetchError,
    SourceFormatError,
    StorageError,
)
from emr_instances.models import SCHEMA_VERSION, InstanceRecord, Payload
from emr_instances.reporting import (
    PayloadDiff,
    PriceChange,
    diff_payloads,
    payloads_semantically_equal,
    render_summary_markdown,
)
from emr_instances.schema import dump_schema, load_schema, validate_payload
from emr_instances.validation import (
    CoverageReport,
    evaluate_coverage,
    validate_coverage,
)

__all__ = [
    "SCHEMA_VERSION",
    "AwsClients",
    "CollectConfig",
    "CollectedSources",
    "CollectionResult",
    "CoverageError",
    "CoverageReport",
    "EmrInstancesError",
    "InstanceRecord",
    "Payload",
    "PayloadDiff",
    "PriceChange",
    "ReleaseNotFoundError",
    "SchemaValidationError",
    "SourceFetchError",
    "SourceFormatError",
    "StorageError",
    "build_clients",
    "build_payload",
    "build_records",
    "collect_catalog",
    "collect_records",
    "diff_payloads",
    "dump_schema",
    "evaluate_coverage",
    "load_schema",
    "payloads_semantically_equal",
    "render_summary_markdown",
    "validate_coverage",
    "validate_payload",
]
