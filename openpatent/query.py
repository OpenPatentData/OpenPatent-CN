"""Shared, bounded read-only queries used by Python, CLI and stdio MCP."""
import os
from pathlib import Path
from typing import Any

from .database import PatentAnalyticsService


def data_path(path=None):
    if path or os.getenv("OPENPATENT_DATA"):
        return Path(path or os.environ["OPENPATENT_DATA"]).expanduser().resolve()
    base = Path.home() / ".openpatent"
    for folder in (base / "full", base / "demo"):
        if (folder / "current.json").is_file():
            return folder
    return base / "full"


def clean(value):
    if not value.strip() or len(value) > 200:
        raise ValueError("查询内容须为 1–200 个字符")
    return value.strip()


class Patents:
    def __init__(self, path=None):
        folder = data_path(path)
        if not (folder / "current.json").is_file():
            raise ValueError(f"未找到本地数据 {folder}，请用 --data 指向包含 current.json 的目录，或运行 openpatent download --help")
        self.db = PatentAnalyticsService(folder)
        m = self.db.snapshot.manifest
        self.info = dict(snapshotId=m["snapshot_id"], subset=bool(m.get("subset") or m.get("sample_rows_limit")),
                         coverageThrough=m.get("coverage_through"), legalStatusAvailable=False,
                         latestApplicationYear=m.get("latest_application_year"))

    def result(self, data):
        return {**self.info, **data}

    @staticmethod
    def bounds(page, limit):
        if not 1 <= page <= 10000000 or not 1 <= limit <= 100:
            raise ValueError("page 须在 1–10000000，limit 须在 1–100")

    def status(self) -> dict[str, Any]:
        """Read local snapshot counts, observed application year and coverage limitations."""
        return self.result({**self.db.health(), "counts": self.db.snapshot.manifest["counts"]})

    def applicants(self, name: str, page: int = 1, limit: int = 20) -> dict[str, Any]:
        """Find applicants using exact, prefix, then substring fallback. Use company for totals."""
        self.bounds(page, limit)
        return self.result(self.db.search_companies(clean(name), page, limit))

    def company(self, name: str, credit: str = "", page: int = 1, limit: int = 20) -> dict[str, Any]:
        """Exact applicant portfolio deduplicated by application, with yearly and IPC statistics."""
        self.bounds(page, limit)
        return self.result(self.db.company_portfolio(clean(name), credit.strip() or None, page, limit))

    def search(self, keyword: str = "", year: int | None = None, ipc: str = "",
               page: int = 1, limit: int = 20) -> dict[str, Any]:
        """Search title substring, filing year and main IPC prefix. Rows are publication records."""
        self.bounds(page, limit)
        return self.result(self.db.search_titles(clean(keyword) if keyword else "", year, ipc, page, limit))

    def patent(self, number: str) -> dict[str, Any]:
        """Look up application, publication or grant number. Grants do not imply current validity."""
        return self.result(self.db.patent_detail(clean(number)) or {"records": []})

    def trends(self, start: int, end: int, patent_type: str = "") -> dict[str, Any]:
        """Annual application counts by original type. Do not sum categories to deduplicate."""
        if not 1 <= start <= end <= 9999:
            raise ValueError("请检查起止年份")
        return self.result(self.db.trends(start, end, patent_type or None))
