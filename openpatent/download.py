"""Install trusted offline or HTTPS release parts into a fresh directory."""
import hashlib
import json
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

from .database import PatentWarehouseSnapshot


def source_file(base, name):
    if base.startswith("https://"):
        return urlopen(base.rstrip("/") + "/" + name, timeout=90)
    return (Path(base).expanduser() / name).open("rb")


def blocks(base, kind, parts):
    for index, part in enumerate(parts, 1):
        name = part["name"]
        if not re.fullmatch(rf"{kind}\.tar(?:\.\d{{3}})?", name):
            raise ValueError("无效的分卷文件名")
        print(f"[{index}/{len(parts)}] {name}", file=sys.stderr)
        digest = hashlib.sha256()
        n = 0
        with source_file(base, name) as f:
            while block := f.read(1024**2):
                digest.update(block)
                n += len(block)
                yield block
        if n != part["size"] or digest.hexdigest() != part["sha256"]:
            raise ValueError(f"分卷校验失败 {name}")


class Reader:
    def __init__(self, chunks):
        self.chunks = chunks
        self.buffer = b""

    def read(self, size):
        while len(self.buffer) < size:
            block = next(self.chunks, None)
            if block is None:
                break
            self.buffer += block
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data


def install(base, kind, target):
    if target.exists():
        raise ValueError(f"保留已有目录 {target}，请选择新目录")
    with source_file(base, kind + ".json") as f:
        manifest = json.load(f)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        tmp = Path(staging) / "snapshot"
        tmp.mkdir()
        chunks = blocks(base, kind, manifest["parts"])
        with tarfile.open(fileobj=Reader(chunks), mode="r|", bufsize=1024**2) as tar:
            for item in tar:
                dest = (tmp / item.name).resolve()
                if not item.isfile() or tmp.resolve() not in dest.parents:
                    raise ValueError("无效的文件路径或类型")
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(item) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out, length=1024**2)
        for _ in chunks:  # Include final tar padding in the digest.
            pass
        snap = PatentWarehouseSnapshot.open(tmp)
        if snap.manifest["snapshot_id"] != manifest["snapshot"]:
            raise ValueError("快照版本不匹配")
        for entry in snap.manifest["files"]:
            path = (snap.snapshot_dir / entry["relative_path"]).resolve()
            if tmp.resolve() not in path.parents or path.stat().st_size != entry["size_bytes"]:
                raise ValueError("数据文件不完整")
        snap.search_catalog_path()
        tmp.rename(target)
    return {"path": str(target), "snapshotId": manifest["snapshot"]}
