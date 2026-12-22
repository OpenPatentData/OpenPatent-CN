import csv
import tempfile
import unittest
from pathlib import Path

from openpatent.database import (REQUIRED_SOURCE_COLUMNS, BuildOptions, PatentWarehouseBuilder,
                                 PatentSearchCatalogBuilder, PatentWarehouseError)
from openpatent.download import install
from openpatent.query import Patents
from scripts.pack import pack


class LocalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        src = cls.root / "records.csv"
        with src.open("w", encoding="utf-8", newline="") as f:
            out = csv.DictWriter(f, fieldnames=REQUIRED_SOURCE_COLUMNS)
            out.writeheader()
            for i in range(6):
                row = dict(专利名称="示例电池", 专利类型="发明", 申请人="示例公司；联合机构",
                           申请号=f"CN{i}.0", 公开公告号=f"CN{i}A", 申请日=f"{2020+i}-02-03",
                           IPC主分类号="H01M" if i else "B01D", 统一社会信用代码="AA;BB")
                out.writerow(row)
            out.writerow(dict(row, 授权公告号="CN5B"))
        cls.db = cls.root / "db"
        PatentWarehouseBuilder(BuildOptions(src, cls.db, "unit")).build()
        PatentSearchCatalogBuilder(cls.db).build()
        cls.p = Patents(cls.db)

    def test_portfolio_window_and_ipc(self):
        row = self.p.applicants("示例")["items"][0]
        self.assertEqual((row["patentCount"], row["recentFiveYearCount"], row["ipcSectionCount"]), (6, 5, 2))
        self.assertEqual(self.p.company("示例公司", "AA")["total"], 6)
        self.assertEqual(self.p.company("联合机构")["total"], 6)
        self.assertEqual(self.p.company("没有匹配")["total"], 0)
        with self.assertRaises(PatentWarehouseError):
            self.p.company("示例公司", "BB")

    def test_search_and_detail(self):
        self.assertEqual(len(self.p.search("电池", 2025, "h01")["items"]), 2)
        self.assertFalse(self.p.search("电池%", 2025)["items"])
        self.assertEqual(len(self.p.patent("cn5.0")["records"]), 2)
        for num in ("CN5A", "cn5b"):
            self.assertEqual(self.p.patent(num)["applicationNumber"], "CN5.0")
        self.assertEqual(self.p.trends(2025, 2025)["items"][0]["patentCount"], 1)
        with self.assertRaises(ValueError):
            self.p.search("电池", limit=101)

    def test_split_restore_and_reject_bad_part(self):
        dest = self.root / "parts"
        pack(self.db, dest, "full", size=65536)
        target = self.root / "new"
        install(str(dest), "full", target)
        self.assertEqual(Patents(target).status(), self.p.status())
        with self.assertRaises(ValueError):
            install(str(dest), "full", target)
        with sorted(dest.glob("full.tar.*"))[-1].open("ab") as f:
            f.write(b"x")
        with self.assertRaises(ValueError):
            install(str(dest), "full", self.root / "broken")
        self.assertFalse((self.root / "broken").exists())
