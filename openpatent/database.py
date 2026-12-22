from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import duckdb


SCHEMA_VERSION = "openpatent-warehouse-v1"
CONVERTER_VERSION = "1.2.0"
CATALOG_SCHEMA_VERSION = "openpatent-search-catalog-v1"
REQUIRED_SOURCE_COLUMNS = (
    "专利名称", "专利类型", "申请人", "申请人类型", "申请人地址", "申请人地区", "申请人城市", "申请人区县",
    "申请号", "申请日", "申请年份", "公开公告号", "公开公告日", "公开公告年份", "授权公告号", "授权公告日",
    "授权公告年份", "IPC分类号", "IPC主分类号", "发明人", "摘要文本", "主权项内容", "当前权利人",
    "当前专利权人地址", "专利权人类型", "统一社会信用代码", "引证次数", "被引证次数", "自引次数", "他引次数",
    "被自引次数", "被他引次数", "家族引证次数", "家族被引证次数",
)
SNAPSHOT_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")
NORMALIZED_WHITESPACE_SQL = r"[[:space:]\x{0085}\x{00A0}\x{1680}\x{2000}-\x{200A}\x{2028}\x{2029}\x{202F}\x{205F}\x{3000}]+"
NORMALIZED_WHITESPACE_PY = re.compile(r"[ \t\n\r\f\v\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+")


class PatentWarehouseError(RuntimeError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_write_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _file_sha256(path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _source_fingerprint(path: Path, include_sha256: bool) -> dict[str, Any]:
    stat = path.stat()
    payload: dict[str, Any] = {"size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    if include_sha256:
        payload["sha256"] = _file_sha256(path)
    else:
        with path.open("rb") as handle:
            head = handle.read(1024 * 1024)
            if stat.st_size > len(head):
                handle.seek(max(0, stat.st_size - 1024 * 1024))
            tail = handle.read(1024 * 1024)
        payload["bounded_fingerprint"] = hashlib.sha256(head + tail).hexdigest()
    return payload


def _quote_sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _parquet_files(path: Path) -> list[Path]:
    return sorted(candidate for candidate in path.rglob("*.parquet") if candidate.is_file())


def _manifest_files(snapshot_dir: Path, include_hashes: bool) -> list[dict[str, Any]]:
    files = []
    for path in _parquet_files(snapshot_dir):
        item = {"relative_path": path.relative_to(snapshot_dir).as_posix(), "size_bytes": path.stat().st_size}
        if include_hashes:
            item["sha256"] = _file_sha256(path)
        files.append(item)
    return files


def _safe_replace_phase_directory(staging_dir: Path, phase: str, *, create: bool = True) -> Path:
    target = staging_dir / phase
    if target.exists():
        if target.parent != staging_dir or phase not in {"full", "metadata", "parties", "marts"}:
            raise PatentWarehouseError("unsafe_phase_cleanup")
        shutil.rmtree(target)
    if create:
        target.mkdir(parents=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _read_csv_relation(source: Path, sample_rows: int | None = None) -> str:
    relation = (
        "read_csv("
        f"{_quote_sql_string(str(source))}, header=true, all_varchar=true, encoding='utf-8', "
        "delim=',', quote='\"', escape='\"', strict_mode=true, null_padding=false, ignore_errors=false)"
    )
    return f"(SELECT * FROM {relation} LIMIT {int(sample_rows)})" if sample_rows is not None else relation


NORMALIZED_SELECT = f"""
SELECT
    row_number() OVER ()::BIGINT AS source_row_number,
    trim(coalesce("专利名称", '')) AS patent_name,
    trim(coalesce("专利类型", '')) AS patent_type,
    trim(coalesce("申请人", '')) AS applicant_raw,
    regexp_replace(trim(coalesce("申请人", '')), '{NORMALIZED_WHITESPACE_SQL}', '', 'g') AS applicant_normalized,
    trim(coalesce("申请人类型", '')) AS applicant_type,
    trim(coalesce("申请人地址", '')) AS applicant_address,
    trim(coalesce("申请人地区", '')) AS applicant_region,
    trim(coalesce("申请人城市", '')) AS applicant_city,
    trim(coalesce("申请人区县", '')) AS applicant_district,
    trim(coalesce("申请号", '')) AS application_number,
    upper(regexp_replace(trim(coalesce("申请号", '')), '{NORMALIZED_WHITESPACE_SQL}', '', 'g')) AS application_number_normalized,
    trim(coalesce("申请日", '')) AS application_date_raw,
    coalesce(try_strptime(trim("申请日"), '%Y-%m-%d')::DATE, try_strptime(trim("申请日"), '%Y/%m/%d')::DATE, try_strptime(trim("申请日"), '%Y%m%d')::DATE) AS application_date,
    coalesce(try_cast(trim("申请年份") AS INTEGER), year(application_date)) AS application_year,
    trim(coalesce("申请年份", '')) AS application_year_raw,
    trim(coalesce("公开公告号", '')) AS publication_number,
    trim(coalesce("公开公告日", '')) AS publication_date_raw,
    coalesce(try_strptime(trim("公开公告日"), '%Y-%m-%d')::DATE, try_strptime(trim("公开公告日"), '%Y/%m/%d')::DATE, try_strptime(trim("公开公告日"), '%Y%m%d')::DATE) AS publication_date,
    coalesce(try_cast(trim("公开公告年份") AS INTEGER), year(publication_date)) AS publication_year,
    trim(coalesce("公开公告年份", '')) AS publication_year_raw,
    trim(coalesce("授权公告号", '')) AS grant_number,
    trim(coalesce("授权公告日", '')) AS grant_date_raw,
    coalesce(try_strptime(trim("授权公告日"), '%Y-%m-%d')::DATE, try_strptime(trim("授权公告日"), '%Y/%m/%d')::DATE, try_strptime(trim("授权公告日"), '%Y%m%d')::DATE) AS grant_date,
    coalesce(try_cast(trim("授权公告年份") AS INTEGER), year(grant_date)) AS grant_year,
    trim(coalesce("授权公告年份", '')) AS grant_year_raw,
    trim(coalesce("IPC分类号", '')) AS ipc_codes,
    trim(coalesce("IPC主分类号", '')) AS ipc_main,
    upper(substr(trim(coalesce("IPC主分类号", '')), 1, 1)) AS ipc_section,
    trim(coalesce("发明人", '')) AS inventors,
    trim(coalesce("摘要文本", '')) AS abstract_text,
    trim(coalesce("主权项内容", '')) AS principal_claim,
    trim(coalesce("当前权利人", '')) AS current_owner_raw,
    regexp_replace(trim(coalesce("当前权利人", '')), '{NORMALIZED_WHITESPACE_SQL}', '', 'g') AS current_owner_normalized,
    trim(coalesce("当前专利权人地址", '')) AS current_owner_address,
    trim(coalesce("专利权人类型", '')) AS current_owner_type,
    upper(regexp_replace(trim(coalesce("统一社会信用代码", '')), '{NORMALIZED_WHITESPACE_SQL}', '', 'g')) AS unified_credit_code,
    try_cast(trim("引证次数") AS BIGINT) AS citation_count,
    try_cast(trim("被引证次数") AS BIGINT) AS cited_by_count,
    try_cast(trim("自引次数") AS BIGINT) AS self_citation_count,
    try_cast(trim("他引次数") AS BIGINT) AS external_citation_count,
    try_cast(trim("被自引次数") AS BIGINT) AS self_cited_by_count,
    try_cast(trim("被他引次数") AS BIGINT) AS external_cited_by_count,
    try_cast(trim("家族引证次数") AS BIGINT) AS family_citation_count,
    try_cast(trim("家族被引证次数") AS BIGINT) AS family_cited_by_count,
    substr(sha256(regexp_replace(trim(coalesce("申请人", '')), '{NORMALIZED_WHITESPACE_SQL}', '', 'g')), 1, 1) AS applicant_bucket,
    CASE WHEN trim(coalesce("申请号", '')) <> ''
        THEN upper(regexp_replace(trim("申请号"), '{NORMALIZED_WHITESPACE_SQL}', '', 'g'))
        ELSE sha256(concat_ws('|', trim(coalesce("专利名称", '')), trim(coalesce("申请人", '')), trim(coalesce("申请日", '')), trim(coalesce("公开公告号", '')))) END AS lifecycle_key,
    sha256(concat_ws('|', trim(coalesce("申请号", '')), trim(coalesce("公开公告号", '')), trim(coalesce("授权公告号", '')), trim(coalesce("专利类型", '')))) AS source_record_key,
    sha256(concat_ws('|', trim(coalesce("专利名称", '')), trim(coalesce("专利类型", '')), trim(coalesce("申请人", '')),
        trim(coalesce("申请号", '')), trim(coalesce("申请日", '')), trim(coalesce("公开公告号", '')), trim(coalesce("公开公告日", '')),
        trim(coalesce("授权公告号", '')), trim(coalesce("授权公告日", '')), trim(coalesce("IPC分类号", '')),
        trim(coalesce("摘要文本", '')), trim(coalesce("主权项内容", '')), trim(coalesce("当前权利人", '')),
        trim(coalesce("统一社会信用代码", '')))) AS source_content_hash
FROM {{source_relation}}
"""

METADATA_COLUMNS = """source_row_number, patent_name, patent_type, applicant_raw, applicant_normalized,
applicant_type, applicant_address, applicant_region, applicant_city, applicant_district,
application_number, application_number_normalized, application_date_raw, application_date,
try_cast(application_year AS INTEGER) AS application_year, application_year_raw,
publication_number, publication_date_raw, publication_date, publication_year, publication_year_raw,
grant_number, grant_date_raw, grant_date, grant_year, grant_year_raw,
ipc_codes, ipc_main, ipc_section, current_owner_raw, current_owner_normalized, current_owner_address,
current_owner_type, unified_credit_code, citation_count, cited_by_count, self_citation_count,
external_citation_count, self_cited_by_count, external_cited_by_count, family_citation_count,
family_cited_by_count, applicant_bucket, lifecycle_key, source_record_key, source_content_hash"""


@dataclass(frozen=True)
class BuildOptions:
    source: Path
    warehouse_root: Path
    snapshot_id: str
    sample_rows: int | None = None
    threads: int = 4
    memory_limit: str = "4GB"
    include_source_sha256: bool = True
    include_output_sha256: bool = True
    restart_from: str | None = None


class PatentWarehouseBuilder:
    def __init__(self, options: BuildOptions, progress: Callable[[dict[str, Any]], None] | None = None):
        self.options = options
        self.progress = progress or (lambda _event: None)
        if not SNAPSHOT_ID_PATTERN.fullmatch(options.snapshot_id):
            raise PatentWarehouseError("invalid_snapshot_id")
        if options.sample_rows is not None and options.sample_rows < 1:
            raise PatentWarehouseError("invalid_sample_rows")
        if options.restart_from not in {None, "full", "metadata", "parties", "marts"}:
            raise PatentWarehouseError("invalid_restart_phase")
        if not options.source.is_file():
            raise PatentWarehouseError("source_not_found")
        self.root = options.warehouse_root.resolve()
        self.staging = self.root / ".staging" / options.snapshot_id
        self.snapshot = self.root / "snapshots" / options.snapshot_id
        self.state_path = self.staging / "build-state.json"
        self.scratch = (self.root / ".scratch" / f"{options.snapshot_id}-build").resolve()
        self.publish_intent = self.root / ".publish-intents" / f"{options.snapshot_id}.json"
        self.source_relation = _read_csv_relation(options.source.resolve(), options.sample_rows)

    def _connect(self) -> duckdb.DuckDBPyConnection:
        self.scratch.mkdir(parents=True, exist_ok=True, mode=0o700)
        connection = duckdb.connect(":memory:")
        connection.execute(f"SET threads={max(1, min(self.options.threads, 16))}")
        connection.execute(f"SET memory_limit={_quote_sql_string(self.options.memory_limit)}")
        connection.execute(f"SET temp_directory={_quote_sql_string(str(self.scratch))}")
        connection.execute("SET preserve_insertion_order=false")
        return connection

    def _cleanup_scratch(self) -> None:
        expected_parent = (self.root / ".scratch").resolve()
        if self.scratch.exists():
            if self.scratch.parent != expected_parent:
                raise PatentWarehouseError("unsafe_scratch_cleanup")
            shutil.rmtree(self.scratch)

    def _recover_publish_intent(self) -> dict[str, Any] | None:
        if not self.snapshot.exists():
            return None
        if not self.publish_intent.is_file():
            raise PatentWarehouseError("snapshot_already_exists")
        try:
            intent = json.loads(self.publish_intent.read_text(encoding="utf-8"))
            manifest_path = self.snapshot / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PatentWarehouseError("publish_recovery_invalid") from exc
        source_stat = self.options.source.stat()
        source = manifest.get("source", {})
        manifest_sha256 = _file_sha256(manifest_path)
        if (
            intent.get("schema_version") != SCHEMA_VERSION
            or intent.get("snapshot_id") != self.options.snapshot_id
            or intent.get("manifest_sha256") != manifest_sha256
            or manifest.get("schema_version") != SCHEMA_VERSION
            or manifest.get("snapshot_id") != self.options.snapshot_id
            or manifest.get("publication_state") != "validated"
            or source.get("size_bytes") != source_stat.st_size
            or source.get("mtime_ns") != source_stat.st_mtime_ns
        ):
            raise PatentWarehouseError("publish_recovery_mismatch")
        _json_write_atomic(self.root / "current.json", {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": self.options.snapshot_id,
            "manifest_sha256": manifest_sha256,
            "published_at": _utc_now(),
        })
        self.publish_intent.unlink()
        self.progress({"phase": "publish_recovered", "snapshotId": self.options.snapshot_id})
        return manifest

    def _state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {"schema_version": SCHEMA_VERSION, "converter_version": CONVERTER_VERSION,
                    "snapshot_id": self.options.snapshot_id, "sample_rows_limit": self.options.sample_rows, "completed": {}}
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PatentWarehouseError("invalid_build_state") from exc
        if (state.get("schema_version") != SCHEMA_VERSION or state.get("converter_version") != CONVERTER_VERSION
                or state.get("snapshot_id") != self.options.snapshot_id
                or state.get("sample_rows_limit") != self.options.sample_rows):
            raise PatentWarehouseError("build_state_mismatch")
        return state

    def _mark(self, phase: str, payload: dict[str, Any]) -> None:
        state = self._state()
        state["updated_at"] = _utc_now()
        state.setdefault("completed", {})[phase] = payload
        _json_write_atomic(self.state_path, state)
        self.progress({"phase": phase, **payload})

    def _phase_completed(self, phase: str) -> bool:
        return phase in self._state().get("completed", {})

    def _rewind(self, phase: str) -> None:
        phases = ["full", "metadata", "parties", "marts", "validation"]
        start = phases.index(phase)
        state = self._state()
        for candidate in phases[start:]:
            state.get("completed", {}).pop(candidate, None)
            directory = self.staging / candidate
            if directory.exists():
                if directory.parent != self.staging:
                    raise PatentWarehouseError("unsafe_phase_cleanup")
                shutil.rmtree(directory)
        state["updated_at"] = _utc_now()
        _json_write_atomic(self.state_path, state)
        self.progress({"phase": "rewind", "restartFrom": phase})

    def _preflight(self, connection: duckdb.DuckDBPyConnection) -> None:
        description = connection.execute(f"DESCRIBE SELECT * FROM {self.source_relation} LIMIT 0").fetchall()
        columns = {row[0] for row in description}
        if not set(REQUIRED_SOURCE_COLUMNS).issubset(columns):
            raise PatentWarehouseError("source_schema_mismatch")
        if connection.execute(f"SELECT 1 FROM {self.source_relation} LIMIT 1").fetchone() is None:
            raise PatentWarehouseError("source_empty")

    def _build_full(self, connection: duckdb.DuckDBPyConnection) -> int:
        full_dir = _safe_replace_phase_directory(self.staging, "full", create=False)
        select_sql = NORMALIZED_SELECT.replace("{source_relation}", self.source_relation)
        connection.execute(
            f"COPY ({select_sql}) TO {_quote_sql_string(str(full_dir))} "
            "(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880, PARTITION_BY (application_year))"
        )
        if not _parquet_files(full_dir):
            raise PatentWarehouseError("full_dataset_missing")
        return int(connection.execute(
            f"SELECT count(*) FROM read_parquet({_quote_sql_string(str(full_dir / '*' / '*.parquet'))}, hive_partitioning=true)"
        ).fetchone()[0])

    def _build_metadata(self, connection: duckdb.DuckDBPyConnection) -> int:
        metadata_dir = _safe_replace_phase_directory(self.staging, "metadata", create=False)
        full_glob = _quote_sql_string(str(self.staging / "full" / "*" / "*.parquet"))
        connection.execute(
            f"COPY (SELECT {METADATA_COLUMNS} FROM read_parquet({full_glob}, hive_partitioning=true)) "
            f"TO {_quote_sql_string(str(metadata_dir))} "
            "(FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880, PARTITION_BY (applicant_bucket))"
        )
        if not _parquet_files(metadata_dir):
            raise PatentWarehouseError("metadata_dataset_missing")
        return int(connection.execute(
            f"SELECT count(*) FROM read_parquet({_quote_sql_string(str(metadata_dir / '*' / '*.parquet'))}, hive_partitioning=true)"
        ).fetchone()[0])

    def _build_parties(self, connection: duckdb.DuckDBPyConnection) -> int:
        parties_dir = _safe_replace_phase_directory(self.staging, "parties", create=False)
        metadata_glob = _quote_sql_string(str(self.staging / "metadata" / "*" / "*.parquet"))
        normalized_whitespace = _quote_sql_string(NORMALIZED_WHITESPACE_SQL)
        connection.execute(f"""COPY (
            WITH base AS (
                SELECT *, string_split_regex(applicant_raw, '[;；]') AS applicant_parties,
                    string_split_regex(unified_credit_code, '[;；]') AS credit_codes
                FROM read_parquet({metadata_glob}, hive_partitioning=true)
            ), expanded AS (
                SELECT base.*, trim(party) AS party_raw, ordinal,
                    len(applicant_parties) AS party_count, len(credit_codes) AS credit_count
                FROM base, unnest(applicant_parties) WITH ORDINALITY AS split(party, ordinal)
            )
            SELECT lifecycle_key, source_record_key, source_content_hash, source_row_number,
                party_raw, regexp_replace(party_raw, {normalized_whitespace}, '', 'g') AS party_normalized,
                CASE
                    WHEN credit_count = party_count THEN upper(regexp_replace(trim(list_extract(credit_codes, ordinal)), {normalized_whitespace}, '', 'g'))
                    WHEN party_count = 1 THEN unified_credit_code
                    ELSE ''
                END AS party_credit_code,
                substr(sha256(regexp_replace(party_raw, {normalized_whitespace}, '', 'g')), 1, 1) AS party_bucket,
                party_count, ordinal AS party_ordinal,
                patent_name, patent_type, applicant_type, application_number, application_number_normalized,
                application_date, application_year, publication_number, publication_date,
                grant_number, grant_date, ipc_codes, ipc_main, ipc_section, cited_by_count
            FROM expanded WHERE party_raw <> ''
        ) TO {_quote_sql_string(str(parties_dir))}
        (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880, PARTITION_BY (party_bucket))""")
        if not _parquet_files(parties_dir):
            raise PatentWarehouseError("party_dataset_missing")
        return int(connection.execute(
            f"SELECT count(*) FROM read_parquet({_quote_sql_string(str(parties_dir / '*' / '*.parquet'))}, hive_partitioning=true)"
        ).fetchone()[0])

    def _build_marts(self, connection: duckdb.DuckDBPyConnection) -> dict[str, int]:
        marts_dir = _safe_replace_phase_directory(self.staging, "marts")
        parties_glob = _quote_sql_string(str(self.staging / "parties" / "*" / "*.parquet"))
        relation = f"read_parquet({parties_glob}, hive_partitioning=true)"
        self.latest_year = connection.execute(
            f"SELECT max(application_year) FROM {relation} WHERE application_year BETWEEN 1800 AND 9999"
        ).fetchone()[0]
        last_year = int(self.latest_year or 0)
        portfolio = marts_dir / "company_portfolio.parquet"
        year_type = marts_dir / "year_type.parquet"
        ipc = marts_dir / "ipc_main.parquet"
        connection.execute(f"""COPY (
            WITH lifecycle AS (
                SELECT party_normalized, max(party_raw) AS party_raw, party_credit_code, lifecycle_key,
                    max(application_number_normalized) AS application_number_normalized,
                    bool_or(patent_type LIKE '%发明%') AS is_invention,
                    bool_or(patent_type LIKE '%实用新型%') AS is_utility_model,
                    bool_or(patent_type LIKE '%外观%') AS is_design,
                    bool_or(grant_number <> '') AS has_grant,
                    min(application_date) AS application_date, max(application_year) AS application_year,
                    max(coalesce(cited_by_count, 0)) AS cited_by_count,
                    bit_or(CASE WHEN ipc_section BETWEEN 'A' AND 'H'
                                THEN 1 << (ascii(ipc_section) - 65) ELSE 0 END) AS section_mask,
                    count(*) AS source_row_count
                FROM {relation} WHERE party_normalized <> ''
                GROUP BY party_normalized, party_credit_code, lifecycle_key
            )
            SELECT party_normalized AS applicant_normalized, max(party_raw) AS applicant_raw,
                party_credit_code AS unified_credit_code, sum(source_row_count)::BIGINT AS source_row_count,
                count(*)::BIGINT AS patent_count,
                count(*) FILTER (WHERE application_number_normalized <> '')::BIGINT AS application_count,
                count(*) FILTER (WHERE is_invention)::BIGINT AS invention_count,
                count(*) FILTER (WHERE is_utility_model)::BIGINT AS utility_model_count,
                count(*) FILTER (WHERE is_design)::BIGINT AS design_count,
                count(*) FILTER (WHERE has_grant)::BIGINT AS grant_record_count,
                count(*) FILTER (WHERE application_year BETWEEN {last_year - 4} AND {last_year})::BIGINT AS recent_five_year_count,
                min(application_date) AS first_application_date, max(application_date) AS latest_application_date,
                sum(cited_by_count)::BIGINT AS cited_by_count,
                bit_count(bit_or(section_mask))::BIGINT AS ipc_section_count
            FROM lifecycle GROUP BY party_normalized, party_credit_code
        ) TO {_quote_sql_string(str(portfolio))} (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 122880)""")
        connection.execute(f"""COPY (
            SELECT application_year, patent_type, count(*)::BIGINT AS source_row_count,
                count(DISTINCT lifecycle_key)::BIGINT AS patent_count,
                count(DISTINCT party_normalized) FILTER (WHERE party_normalized <> '')::BIGINT AS applicant_count
            FROM {relation} GROUP BY application_year, patent_type
        ) TO {_quote_sql_string(str(year_type))} (FORMAT PARQUET, COMPRESSION ZSTD)""")
        connection.execute(f"""COPY (
            SELECT application_year, ipc_section, ipc_main, count(DISTINCT lifecycle_key)::BIGINT AS patent_count,
                count(DISTINCT party_normalized) FILTER (WHERE party_normalized <> '')::BIGINT AS applicant_count
            FROM {relation} WHERE ipc_main <> '' GROUP BY application_year, ipc_section, ipc_main
        ) TO {_quote_sql_string(str(ipc))} (FORMAT PARQUET, COMPRESSION ZSTD)""")
        return {
            "company_portfolio_rows": int(connection.execute(f"SELECT count(*) FROM read_parquet({_quote_sql_string(str(portfolio))})").fetchone()[0]),
            "year_type_rows": int(connection.execute(f"SELECT count(*) FROM read_parquet({_quote_sql_string(str(year_type))})").fetchone()[0]),
            "ipc_main_rows": int(connection.execute(f"SELECT count(*) FROM read_parquet({_quote_sql_string(str(ipc))})").fetchone()[0]),
        }

    def _validate(self, connection: duckdb.DuckDBPyConnection, expected_rows: int) -> dict[str, int]:
        full_glob = _quote_sql_string(str(self.staging / "full" / "*" / "*.parquet"))
        metadata_glob = _quote_sql_string(str(self.staging / "metadata" / "*" / "*.parquet"))
        parties_glob = _quote_sql_string(str(self.staging / "parties" / "*" / "*.parquet"))
        full_rows = int(connection.execute(f"SELECT count(*) FROM read_parquet({full_glob}, hive_partitioning=true)").fetchone()[0])
        metadata_rows = int(connection.execute(f"SELECT count(*) FROM read_parquet({metadata_glob}, hive_partitioning=true)").fetchone()[0])
        party_rows = int(connection.execute(f"SELECT count(*) FROM read_parquet({parties_glob}, hive_partitioning=true)").fetchone()[0])
        if full_rows < 1:
            raise PatentWarehouseError("source_empty")
        if full_rows != expected_rows or metadata_rows != expected_rows:
            raise PatentWarehouseError("row_count_mismatch")
        lifecycle_count = int(connection.execute(f"SELECT count(DISTINCT lifecycle_key) FROM read_parquet({metadata_glob}, hive_partitioning=true)").fetchone()[0])
        date_parse_failures = int(connection.execute(f"""SELECT count(*) FROM read_parquet({metadata_glob}, hive_partitioning=true)
            WHERE (application_date_raw <> '' AND application_date IS NULL)
               OR (publication_date_raw <> '' AND publication_date IS NULL)
               OR (grant_date_raw <> '' AND grant_date IS NULL)""").fetchone()[0])
        missing_application_numbers = int(connection.execute(
            f"SELECT count(*) FROM read_parquet({metadata_glob}, hive_partitioning=true) WHERE application_number_normalized = ''"
        ).fetchone()[0])
        if party_rows < metadata_rows:
            raise PatentWarehouseError("party_row_count_invalid")
        if date_parse_failures > max(1_000, full_rows // 100):
            raise PatentWarehouseError("date_parse_failure_rate_exceeded")
        return {"full_rows": full_rows, "metadata_rows": metadata_rows, "party_rows": party_rows, "lifecycle_count": lifecycle_count,
                "date_parse_failure_rows": date_parse_failures,
                "missing_application_number_rows": missing_application_numbers}

    def build(self) -> dict[str, Any]:
        recovered = self._recover_publish_intent()
        if recovered is not None:
            return recovered
        self.staging.mkdir(parents=True, exist_ok=True)
        started = time.monotonic()
        state = self._state()
        if self.options.restart_from:
            self._rewind(self.options.restart_from)
            state = self._state()
        source_stat = self.options.source.stat()
        existing_source = state.get("source") or {}
        fingerprint_is_reusable = (
            existing_source.get("size_bytes") == source_stat.st_size
            and existing_source.get("mtime_ns") == source_stat.st_mtime_ns
            and ((self.options.include_source_sha256 and bool(existing_source.get("sha256")))
                 or (not self.options.include_source_sha256 and bool(existing_source.get("bounded_fingerprint"))))
        )
        source_fingerprint = existing_source if fingerprint_is_reusable else _source_fingerprint(
            self.options.source, self.options.include_source_sha256
        )
        if state.get("source") and state["source"] != source_fingerprint:
            raise PatentWarehouseError("source_changed_during_resume")
        state["source"] = source_fingerprint
        state["updated_at"] = _utc_now()
        _json_write_atomic(self.state_path, state)
        try:
            with self._connect() as connection:
                self._preflight(connection)
                self._mark("preflight", {"ok": True})
                if not self._phase_completed("full"):
                    phase_started = time.monotonic()
                    full_rows = self._build_full(connection)
                    self._mark("full", {"rows": full_rows, "seconds": round(time.monotonic() - phase_started, 3)})
                else:
                    full_rows = int(self._state()["completed"]["full"]["rows"])
                if not self._phase_completed("metadata"):
                    phase_started = time.monotonic()
                    metadata_rows = self._build_metadata(connection)
                    self._mark("metadata", {"rows": metadata_rows, "seconds": round(time.monotonic() - phase_started, 3)})
                if not self._phase_completed("parties"):
                    phase_started = time.monotonic()
                    party_rows = self._build_parties(connection)
                    self._mark("parties", {"rows": party_rows, "seconds": round(time.monotonic() - phase_started, 3)})
                if not self._phase_completed("marts"):
                    phase_started = time.monotonic()
                    marts = self._build_marts(connection)
                    self._mark("marts", {**marts, "seconds": round(time.monotonic() - phase_started, 3)})
                state_year = connection.execute(
                    "SELECT max(application_year) FROM read_parquet(?) WHERE application_year BETWEEN 1800 AND 9999",
                    [str(self.staging / "marts" / "year_type.parquet")],
                ).fetchone()[0]
                validation = self._validate(connection, full_rows)
                self._mark("validation", validation)
        finally:
            self._cleanup_scratch()
        files = _manifest_files(self.staging, self.options.include_output_sha256)
        manifest = {
            "schema_version": SCHEMA_VERSION, "converter_version": CONVERTER_VERSION,
            "snapshot_id": self.options.snapshot_id, "created_at": _utc_now(), "source": source_fingerprint,
            "sample_rows_limit": self.options.sample_rows,
            "datasets": {"full": "full/*/*.parquet", "metadata": "metadata/*/*.parquet",
                         "parties": "parties/*/*.parquet",
                         "company_portfolio": "marts/company_portfolio.parquet", "year_type": "marts/year_type.parquet",
                         "ipc_main": "marts/ipc_main.parquet"},
            "counts": validation, "files": files, "total_parquet_bytes": sum(item["size_bytes"] for item in files),
            "latest_application_year": state_year,
            "build_seconds": round(time.monotonic() - started, 3), "legal_status_available": False,
            "publication_state": "validated",
        }
        _json_write_atomic(self.staging / "manifest.json", manifest)
        manifest_sha256 = _file_sha256(self.staging / "manifest.json")
        _json_write_atomic(self.publish_intent, {
            "schema_version": SCHEMA_VERSION,
            "snapshot_id": self.options.snapshot_id,
            "manifest_sha256": manifest_sha256,
            "created_at": _utc_now(),
        })
        self.snapshot.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.staging, self.snapshot)
        _json_write_atomic(self.root / "current.json", {
            "schema_version": SCHEMA_VERSION, "snapshot_id": self.options.snapshot_id,
            "manifest_sha256": manifest_sha256, "published_at": _utc_now(),
        })
        self.publish_intent.unlink()
        return manifest


@dataclass(frozen=True)
class PatentWarehouseSnapshot:
    root: Path
    snapshot_dir: Path
    manifest: dict[str, Any]

    @classmethod
    def open(cls, root: Path) -> "PatentWarehouseSnapshot":
        resolved_root = root.resolve()
        try:
            pointer = json.loads((resolved_root / "current.json").read_text(encoding="utf-8"))
            snapshot_id = pointer["snapshot_id"]
            if not SNAPSHOT_ID_PATTERN.fullmatch(snapshot_id):
                raise ValueError
            snapshot_dir = (resolved_root / "snapshots" / snapshot_id).resolve()
            if resolved_root not in snapshot_dir.parents:
                raise ValueError
            manifest_path = snapshot_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
            raise PatentWarehouseError("warehouse_unavailable") from exc
        if manifest.get("schema_version") != SCHEMA_VERSION or manifest.get("snapshot_id") != snapshot_id:
            raise PatentWarehouseError("warehouse_schema_mismatch")
        if pointer.get("manifest_sha256") != _file_sha256(manifest_path):
            raise PatentWarehouseError("warehouse_manifest_mismatch")
        return cls(root=resolved_root, snapshot_dir=snapshot_dir, manifest=manifest)

    def dataset_path(self, name: str) -> str:
        relative = self.manifest.get("datasets", {}).get(name)
        if not isinstance(relative, str):
            raise PatentWarehouseError("warehouse_dataset_missing")
        prefix = relative.split("**", 1)[0]
        candidate = (self.snapshot_dir / prefix).resolve()
        if self.snapshot_dir not in candidate.parents and candidate != self.snapshot_dir:
            raise PatentWarehouseError("warehouse_dataset_invalid")
        return str(self.snapshot_dir / relative)

    @property
    def manifest_sha256(self) -> str:
        return _file_sha256(self.snapshot_dir / "manifest.json")

    def search_catalog_path(self) -> Path | None:
        catalog_dir = self.root / "indexes" / self.manifest["snapshot_id"]
        catalog_path = catalog_dir / "company-search.duckdb"
        manifest_path = catalog_dir / "catalog-manifest.json"
        if not catalog_path.is_file() or not manifest_path.is_file():
            return None
        try:
            catalog_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PatentWarehouseError("warehouse_catalog_invalid") from exc
        if (
            catalog_manifest.get("schema_version") != CATALOG_SCHEMA_VERSION
            or catalog_manifest.get("snapshot_id") != self.manifest["snapshot_id"]
            or catalog_manifest.get("snapshot_manifest_sha256") != self.manifest_sha256
            or catalog_manifest.get("catalog_sha256") != _file_sha256(catalog_path)
        ):
            raise PatentWarehouseError("warehouse_catalog_mismatch")
        return catalog_path


class PatentSearchCatalogBuilder:
    def __init__(self, root: Path, *, threads: int = 4, memory_limit: str = "4GB"):
        self.snapshot = PatentWarehouseSnapshot.open(root)
        self.threads = max(1, min(threads, 16))
        self.memory_limit = memory_limit

    def build(self) -> dict[str, Any]:
        snapshot_id = self.snapshot.manifest["snapshot_id"]
        staging_root = self.snapshot.root / ".catalog-staging"
        staging = staging_root / snapshot_id
        destination = self.snapshot.root / "indexes" / snapshot_id
        if destination.exists():
            raise PatentWarehouseError("warehouse_catalog_already_exists")
        if staging.exists():
            if staging.parent != staging_root:
                raise PatentWarehouseError("unsafe_catalog_cleanup")
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        catalog_path = staging / "company-search.duckdb"
        portfolio_path = self.snapshot.dataset_path("company_portfolio")
        started = time.monotonic()
        connection = duckdb.connect(str(catalog_path))
        try:
            connection.execute(f"SET threads={self.threads}")
            connection.execute(f"SET memory_limit={_quote_sql_string(self.memory_limit)}")
            connection.execute("SET enable_progress_bar=false")
            connection.execute("CREATE TABLE company_search AS SELECT * FROM read_parquet(?)", [portfolio_path])
            connection.execute("CREATE INDEX company_name_idx ON company_search(applicant_normalized)")
            connection.execute("CREATE INDEX company_credit_idx ON company_search(unified_credit_code)")
            connection.execute("ANALYZE company_search")
            row_count = int(connection.execute("SELECT count(*) FROM company_search").fetchone()[0])
        finally:
            connection.close()
        expected_connection = duckdb.connect(":memory:")
        try:
            expected = int(expected_connection.execute(
                "SELECT count(*) FROM read_parquet(?)", [portfolio_path]
            ).fetchone()[0])
        finally:
            expected_connection.close()
        if row_count != expected:
            raise PatentWarehouseError("warehouse_catalog_row_count_mismatch")
        manifest = {
            "schema_version": CATALOG_SCHEMA_VERSION,
            "snapshot_id": snapshot_id,
            "snapshot_manifest_sha256": self.snapshot.manifest_sha256,
            "catalog_sha256": _file_sha256(catalog_path),
            "row_count": row_count,
            "size_bytes": catalog_path.stat().st_size,
            "created_at": _utc_now(),
            "build_seconds": round(time.monotonic() - started, 3),
            "publication_state": "validated",
        }
        _json_write_atomic(staging / "catalog-manifest.json", manifest)
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, destination)
        return manifest


class PatentAnalyticsService:
    def __init__(self, root: Path, *, threads: int = 2, memory_limit: str = "1GB"):
        self.snapshot = PatentWarehouseSnapshot.open(root)
        self.threads = max(1, min(threads, 8))
        self.memory_limit = memory_limit
        self.search_catalog = self.snapshot.search_catalog_path()

    def _connect(self) -> duckdb.DuckDBPyConnection:
        connection = duckdb.connect(":memory:")
        connection.execute(f"SET threads={self.threads}")
        connection.execute(f"SET memory_limit={_quote_sql_string(self.memory_limit)}")
        connection.execute("SET enable_progress_bar=false")
        return connection

    def health(self) -> dict[str, Any]:
        return {"configured": True, "reachable": True, "schemaVersion": self.snapshot.manifest["schema_version"],
                "snapshotId": self.snapshot.manifest["snapshot_id"], "rowCount": self.snapshot.manifest["counts"]["metadata_rows"],
                "legalStatusAvailable": bool(self.snapshot.manifest.get("legal_status_available")),
                "latestApplicationYear": self.snapshot.manifest.get("latest_application_year"),
                "coverageThrough": self.snapshot.manifest.get("coverage_through"),
                "coverageThroughKnown": bool(self.snapshot.manifest.get("coverage_through")),
                "searchCatalogAvailable": self.search_catalog is not None}

    @staticmethod
    def normalize_company_name(value: str) -> str:
        return NORMALIZED_WHITESPACE_PY.sub("", value)

    @staticmethod
    def _like_pattern(value: str, *, prefix: str = "", suffix: str = "") -> str:
        escaped = value.replace("$", "$$").replace("%", "$%").replace("_", "$_")
        return f"{prefix}{escaped}{suffix}"

    def search_companies(self, query: str, page: int, page_size: int) -> dict[str, Any]:
        normalized = self.normalize_company_name(query)
        if len(normalized) < 2:
            raise PatentWarehouseError("company_query_too_short")
        catalog = self.search_catalog
        path = str(catalog) if catalog else self.snapshot.dataset_path("company_portfolio")
        relation = "company_search" if catalog else "read_parquet(?)"
        path_parameters: list[Any] = [] if catalog else [path]
        offset = (page - 1) * page_size
        connection = duckdb.connect(path, read_only=True) if catalog else self._connect()
        try:
            connection.execute("SET enable_progress_bar=false")
            total = 0
            match_mode = "contains"
            match_operator = "LIKE"
            match_value = self._like_pattern(normalized, prefix="%", suffix="%")
            for candidate_mode, candidate_operator, candidate_value in (
                ("exact", "=", normalized),
                ("prefix", "LIKE", self._like_pattern(normalized, suffix="%")),
                ("contains", "LIKE", self._like_pattern(normalized, prefix="%", suffix="%")),
            ):
                candidate_total = int(connection.execute(
                    f"SELECT count(*) FROM {relation} WHERE applicant_normalized {candidate_operator} ? ESCAPE '$'" if candidate_operator == "LIKE"
                    else f"SELECT count(*) FROM {relation} WHERE applicant_normalized = ?",
                    [*path_parameters, candidate_value],
                ).fetchone()[0])
                if candidate_total:
                    total = candidate_total
                    match_mode = candidate_mode
                    match_operator = candidate_operator
                    match_value = candidate_value
                    break
            match_clause = f"applicant_normalized {match_operator} ? ESCAPE '$'" if match_operator == "LIKE" else "applicant_normalized = ?"
            rows = connection.execute(f"""SELECT applicant_raw, unified_credit_code, patent_count, invention_count,
                       utility_model_count, design_count, recent_five_year_count, first_application_date,
                       latest_application_date, cited_by_count, ipc_section_count FROM {relation}
                       WHERE {match_clause} ORDER BY patent_count DESC, applicant_raw, unified_credit_code LIMIT ? OFFSET ?""",
                                      [*path_parameters, match_value, page_size, offset]).fetchall()
        finally:
            connection.close()
        return {"total": total, "page": page, "pageSize": page_size, "matchMode": match_mode, "items": [
            {"companyName": row[0], "unifiedCreditCode": row[1] or None, "patentCount": row[2], "inventionCount": row[3],
             "utilityModelCount": row[4], "designCount": row[5], "recentFiveYearCount": row[6],
             "firstApplicationDate": row[7].isoformat() if row[7] else None,
             "latestApplicationDate": row[8].isoformat() if row[8] else None, "citedByCount": row[9], "ipcSectionCount": row[10]} for row in rows]}

    def company_portfolio(self, company_name: str, credit_code: str | None, page: int, page_size: int) -> dict[str, Any]:
        normalized = self.normalize_company_name(company_name)
        credit = re.sub(r"\s+", "", (credit_code or "").upper())
        bucket = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[0]
        parties = str(self.snapshot.snapshot_dir / "parties" / f"party_bucket={bucket}" / "*.parquet")
        if not list(Path(parties).parent.glob("*.parquet")):
            return {"companyName": company_name, "total": 0, "items": [], "identityStatus": "unmatched"}
        offset = (page - 1) * page_size
        with self._connect() as connection:
            credit_rows = connection.execute(
                """SELECT DISTINCT party_credit_code FROM read_parquet(?, hive_partitioning=true)
                   WHERE party_normalized = ? AND coalesce(party_credit_code, '') <> ''""",
                [parties, normalized],
            ).fetchall()
            observed_credits = {str(row[0]).upper() for row in credit_rows}
            if (credit and observed_credits and credit not in observed_credits):
                raise PatentWarehouseError("patent_company_identity_conflict")
            if not credit and len(observed_credits) > 1:
                raise PatentWarehouseError("patent_company_identity_conflict")
            conditions = ["party_normalized = ?"]
            parameters: list[Any] = [parties, normalized]
            if credit:
                conditions.append("(party_credit_code = ? OR coalesce(party_credit_code, '') = '')")
                parameters.append(credit)
            where = " AND ".join(conditions)
            total = int(connection.execute(f"SELECT count(DISTINCT lifecycle_key) FROM read_parquet(?, hive_partitioning=true) WHERE {where}", parameters).fetchone()[0])
            rows = connection.execute(f"""SELECT lifecycle_key, any_value(patent_name), any_value(patent_type), any_value(application_number),
                       min(application_date), any_value(publication_number) FILTER (WHERE publication_number <> ''), min(publication_date),
                       any_value(grant_number) FILTER (WHERE grant_number <> ''), min(grant_date), any_value(ipc_main),
                       max(coalesce(cited_by_count, 0))::BIGINT FROM read_parquet(?, hive_partitioning=true) WHERE {where}
                       GROUP BY lifecycle_key ORDER BY min(application_date) DESC NULLS LAST, lifecycle_key LIMIT ? OFFSET ?""",
                                      [*parameters, page_size, offset]).fetchall()
            lifecycle_sql = f"""WITH lifecycle AS (
                SELECT lifecycle_key, any_value(patent_type) AS patent_type,
                       bool_or(patent_type LIKE '%发明%') AS is_invention,
                       bool_or(coalesce(grant_number, '') <> '') AS has_grant,
                       min(application_date) AS application_date,
                       any_value(ipc_main) FILTER (WHERE coalesce(ipc_main, '') <> '') AS ipc_main,
                       any_value(application_number) FILTER (WHERE coalesce(application_number, '') <> '') AS application_number
                  FROM read_parquet(?, hive_partitioning=true)
                 WHERE {where}
                 GROUP BY lifecycle_key
            )"""
            type_rows = connection.execute(
                lifecycle_sql + " SELECT patent_type, count(*)::BIGINT FROM lifecycle GROUP BY patent_type ORDER BY count(*) DESC, patent_type",
                parameters,
            ).fetchall()
            year_rows = connection.execute(
                lifecycle_sql + " SELECT year(application_date)::INTEGER, count(*)::BIGINT FROM lifecycle WHERE application_date IS NOT NULL GROUP BY year(application_date) ORDER BY year(application_date)",
                parameters,
            ).fetchall()
            ipc_rows = connection.execute(
                lifecycle_sql + " SELECT substr(ipc_main, 1, 4), count(*)::BIGINT, any_value(application_number) FROM lifecycle WHERE ipc_main IS NOT NULL GROUP BY substr(ipc_main, 1, 4) ORDER BY count(*) DESC, substr(ipc_main, 1, 4)",
                parameters,
            ).fetchall()
            latest_application_date = connection.execute(
                lifecycle_sql + " SELECT max(application_date) FROM lifecycle",
                parameters,
            ).fetchone()[0]
        return {"companyName": company_name, "unifiedCreditCode": credit or None,
                "identityStatus": "unmatched" if not total else "exact_credit" if credit and credit in observed_credits else "exact_name",
                "total": total, "page": page,
                "pageSize": page_size, "legalStatusAvailable": False,
                "analytics": {
                    "typeBreakdown": [{"patentType": row[0] or "未知类型", "count": row[1]} for row in type_rows],
                    "yearTrend": [{"year": row[0], "count": row[1]} for row in year_rows],
                    "ipcBreakdown": [{
                        "ipcMain": row[0], "count": row[1],
                        "sourceRefs": [{
                            "kind": "patent_warehouse",
                            "snapshotId": self.snapshot.manifest["snapshot_id"],
                            "applicationNumber": row[2],
                        }] if row[2] else [],
                    } for row in ipc_rows],
                    "latestApplicationDate": latest_application_date.isoformat() if latest_application_date else None,
                },
                "items": [
            {"lifecycleKey": row[0], "patentName": row[1], "patentType": row[2], "applicationNumber": row[3] or None,
             "applicationDate": row[4].isoformat() if row[4] else None, "publicationNumber": row[5] or None,
             "publicationDate": row[6].isoformat() if row[6] else None, "grantNumber": row[7] or None,
             "grantDate": row[8].isoformat() if row[8] else None, "ipcMain": row[9] or None, "citedByCount": row[10],
             "legalStatus": None} for row in rows]}

    def patent_detail(self, application_number: str) -> dict[str, Any] | None:
        normalized = re.sub(r"[\s　]+", "", application_number.upper())
        if not normalized or len(normalized) > 80:
            raise PatentWarehouseError("invalid_application_number")
        full = self.snapshot.dataset_path("full")
        with self._connect() as connection:
            rows = connection.execute("""SELECT patent_name, patent_type, applicant_raw, unified_credit_code, application_number,
                          application_date, publication_number, publication_date, grant_number, grant_date, ipc_codes, ipc_main,
                          inventors, substr(abstract_text, 1, 4000), substr(principal_claim, 1, 4000), current_owner_raw,
                          cited_by_count, source_record_key FROM read_parquet(?, hive_partitioning=true)
                          WHERE application_number_normalized = ? OR upper(trim(publication_number)) = ?
                             OR upper(trim(grant_number)) = ? ORDER BY publication_date NULLS LAST, grant_date NULLS LAST LIMIT 20""",
                                      [full, normalized, normalized, normalized]).fetchall()
        if not rows:
            return None
        return {"applicationNumber": rows[0][4], "legalStatusAvailable": False, "legalStatus": None, "records": [
            {"patentName": row[0], "patentType": row[1], "applicant": row[2], "unifiedCreditCode": row[3] or None,
             "applicationNumber": row[4] or None, "applicationDate": row[5].isoformat() if row[5] else None,
             "publicationNumber": row[6] or None, "publicationDate": row[7].isoformat() if row[7] else None,
             "grantNumber": row[8] or None, "grantDate": row[9].isoformat() if row[9] else None,
             "ipcCodes": row[10] or None, "ipcMain": row[11] or None, "inventors": row[12] or None,
             "abstract": row[13] or None, "principalClaim": row[14] or None, "currentOwner": row[15] or None,
             "citedByCount": row[16], "sourceRecordKey": row[17]} for row in rows]}

    def trends(self, year_from: int, year_to: int, patent_type: str | None = None) -> dict[str, Any]:
        path = self.snapshot.dataset_path("year_type")
        parameters: list[Any] = [path, year_from, year_to]
        condition = "application_year BETWEEN ? AND ?"
        if patent_type:
            condition += " AND patent_type = ?"
            parameters.append(patent_type)
        with self._connect() as connection:
            rows = connection.execute(f"SELECT application_year, patent_type, patent_count, applicant_count FROM read_parquet(?) WHERE {condition} ORDER BY application_year, patent_type", parameters).fetchall()
        return {"yearFrom": year_from, "yearTo": year_to, "items": [
            {"year": row[0], "patentType": row[1], "patentCount": row[2], "applicantCount": row[3]} for row in rows]}

    def search_titles(self, keyword: str, year: int | None, ipc: str, page: int, page_size: int) -> dict:
        filters, args = [], [self.snapshot.dataset_path("metadata")]
        if keyword.strip():
            filters.append("contains(lower(patent_name), lower(?))")
            args.append(keyword.strip())
        if ipc.strip():
            filters.append("starts_with(upper(trim(ipc_main)), ?)")
            args.append(ipc.strip().upper())
        if year is not None:
            filters.append("application_year = ?")
            args.append(year)
        if not filters:
            raise ValueError("请给出专利名称关键词、申请年份或 IPC 主分类前缀")
        with self._connect() as c:
            cursor = c.execute(f"""
                SELECT patent_name AS patentName, applicant_raw AS applicant,
                       application_number AS applicationNumber, publication_number AS publicationNumber,
                       grant_number AS grantNumber, patent_type AS patentType,
                       cast(application_date AS VARCHAR) AS applicationDate, ipc_main AS ipcMain
                FROM read_parquet(?) WHERE {' AND '.join(filters)}
                ORDER BY application_date DESC NULLS LAST, source_record_key, source_row_number
                LIMIT ? OFFSET ?""", [*args, page_size + 1, (page - 1) * page_size])
            columns = [d[0] for d in cursor.description]
            rows = cursor.fetchall()
        return {"page": page, "pageSize": page_size, "hasMore": len(rows) > page_size,
                "unit": "source_record", "items": [dict(zip(columns, r)) for r in rows[:page_size]]}
