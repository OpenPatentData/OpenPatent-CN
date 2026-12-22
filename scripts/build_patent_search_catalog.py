from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from openpatent.database import PatentSearchCatalogBuilder, PatentWarehouseError


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a validated search catalog for the current patent snapshot.")
    parser.add_argument("--warehouse-root", required=True, type=Path)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--memory-limit", default="4GB")
    return parser.parse_args()


def main() -> int:
    arguments = parse_args()
    try:
        manifest = PatentSearchCatalogBuilder(
            arguments.warehouse_root,
            threads=arguments.threads,
            memory_limit=arguments.memory_limit,
        ).build()
    except PatentWarehouseError as exc:
        print(json.dumps({"status": "failed", "reasonCode": exc.code}, sort_keys=True))
        return 1
    except Exception:
        print(json.dumps({"status": "failed", "reasonCode": "patent_catalog_build_failed"}, sort_keys=True))
        return 1
    print(json.dumps({
        "status": "published",
        "snapshotId": manifest["snapshot_id"],
        "rowCount": manifest["row_count"],
        "sizeBytes": manifest["size_bytes"],
        "buildSeconds": manifest["build_seconds"],
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
