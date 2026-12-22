import argparse
import csv
import json
import os
import sys
import tarfile
from pathlib import Path

import duckdb

from .database import PatentWarehouseError
from .query import Patents


def parser():
    p = argparse.ArgumentParser(prog="openpatent", description="离线查询中国专利 / Offline Chinese patent search")
    p.add_argument("--data", type=Path, help="含 current.json 的本地目录，也可设置 OPENPATENT_DATA")
    sub = p.add_subparsers(dest="cmd", required=True)
    for cmd, help_text in [
        ("applicants", "按名称查找申请人"), ("company", "企业全称查询及统计"),
        ("search", "专利标题、年份及 IPC 检索"), ("patent", "按申请号、公开号或授权号查询"),
        ("trends", "按年份及类型统计"), ("status", "快照信息及覆盖范围")]:
        q = sub.add_parser(cmd, help=help_text)
        if cmd in ("company", "applicants"):
            q.add_argument("name")
        if cmd == "company":
            q.add_argument("--credit", default="")
        if cmd == "search":
            q.add_argument("keyword", nargs="?", default="")
            q.add_argument("--year", type=int)
            q.add_argument("--ipc", default="")
        if cmd in ("company", "applicants", "search"):
            q.add_argument("--page", type=int, default=1)
            q.add_argument("--limit", type=int, default=20)
        if cmd == "patent":
            q.add_argument("number")
        if cmd == "trends":
            q.add_argument("start", type=int)
            q.add_argument("end", type=int)
            q.add_argument("--patent-type", default="")
        q.add_argument("--export", type=Path, help="当前页另存为 .csv 或 .json，不覆盖已有文件")
    sub.add_parser("mcp", help="启动本地 stdio MCP")
    q = sub.add_parser("download", help="从本地分卷目录或 HTTPS Release 目录安装")
    q.add_argument("--source", default=os.getenv("OPENPATENT_RELEASE"), help="可信目录或 HTTPS URL")
    q.add_argument("--kind", choices=["demo", "full"], default="demo")
    return p


def export(data, path):
    if path.suffix.lower() == ".json":
        with path.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return
    if path.suffix.lower() != ".csv":
        raise ValueError("导出仅支持 .csv 或 .json")
    rows = data.get("items", data.get("records", [data]))
    if not rows:
        raise ValueError("无记录可导出")
    with path.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                             else v for k, v in row.items()})


def main():
    p = parser()
    args = vars(p.parse_args())
    cmd, root, output = args.pop("cmd"), args.pop("data"), args.pop("export", None)
    try:
        if cmd == "download":
            from .download import install
            if not args["source"]:
                p.error("请用 --source 指定分卷目录或 HTTPS Release 目录")
            target = root or Path.home() / ".openpatent" / args["kind"]
            result = install(args["source"], args["kind"], target.expanduser().resolve())
        else:
            api = Patents(root)
            if cmd == "mcp":
                from .mcp_server import run
                run(api)
                return 0
            result = getattr(api, cmd)(**args)
        if output:
            export(result, output)
            print(f"已保存 {output}", file=sys.stderr)
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError, PatentWarehouseError, duckdb.Error, tarfile.TarError) as e:
        print(f"openpatent: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
