from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from openpatent.database import BuildOptions, PatentWarehouseBuilder, PatentWarehouseError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a versioned OpenPatent-CN patent Parquet warehouse snapshot.")
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--warehouse-root", required=True, type=Path)
    parser.add_argument("--snapshot-id", required=True)
    parser.add_argument("--sample-rows", type=int)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--memory-limit", default="4GB")
    parser.add_argument("--bounded-source-fingerprint", action="store_true")
    parser.add_argument("--skip-output-hashes", action="store_true")
    parser.add_argument("--restart-from", choices=("full", "metadata", "parties", "marts"))
    return parser.parse_args()


def emit(event: dict[str, object]) -> None:
    print(json.dumps(event, ensure_ascii=False, sort_keys=True), flush=True)


def main() -> int:
    arguments = parse_args()
    try:
        manifest = PatentWarehouseBuilder(
            BuildOptions(
                source=arguments.source,
                warehouse_root=arguments.warehouse_root,
                snapshot_id=arguments.snapshot_id,
                sample_rows=arguments.sample_rows,
                threads=arguments.threads,
                memory_limit=arguments.memory_limit,
                include_source_sha256=not arguments.bounded_source_fingerprint,
                include_output_sha256=not arguments.skip_output_hashes,
                restart_from=arguments.restart_from,
            ),
            progress=emit,
        ).build()
    except PatentWarehouseError as exc:
        emit({"status": "failed", "reasonCode": exc.code})
        return 1
    except Exception:
        emit({"status": "failed", "reasonCode": "patent_warehouse_build_failed"})
        return 1
    emit({"status": "published", "snapshotId": manifest["snapshot_id"],
          "rowCount": manifest["counts"]["metadata_rows"], "parquetBytes": manifest["total_parquet_bytes"],
          "buildSeconds": manifest["build_seconds"]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
