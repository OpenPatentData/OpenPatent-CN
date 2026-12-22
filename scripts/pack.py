"""Create a portable tar stream in release-size parts, without source paths or user metadata."""
import argparse
import hashlib
import json
import tarfile
from pathlib import Path

from openpatent.database import PatentWarehouseSnapshot


class Parts:
    def __init__(self, dest, kind, size):
        self.dest, self.kind, self.size = dest, kind, size
        self.parts = []
        self.file = None

    def finish(self):
        if self.file:
            self.parts.append(dict(name=Path(self.file.name).name, size=self.file.tell(),
                                   sha256=self.hash.hexdigest()))
            self.file.close()
            self.file = None

    def write(self, data):
        view = memoryview(data)
        while view:
            if not self.file:
                suffix = "" if self.kind == "demo" else f".{len(self.parts)+1:03}"
                self.file = (self.dest / f"{self.kind}.tar{suffix}").open("xb")
                self.hash = hashlib.sha256()
            block = view[:self.size - self.file.tell()]
            self.file.write(block)
            self.hash.update(block)
            view = view[len(block):]
            if self.file.tell() == self.size:
                self.finish()


def pack(root, dest, kind, size=1800 * 1024**2):
    snap = PatentWarehouseSnapshot.open(root)
    catalog = snap.search_catalog_path()
    files = [snap.root / "current.json", snap.snapshot_dir / "manifest.json"]
    files += [snap.snapshot_dir / item["relative_path"] for item in snap.manifest["files"]]
    if catalog:
        files += [catalog, catalog.with_name("catalog-manifest.json")]
    dest.mkdir(parents=True, exist_ok=True)
    writer = Parts(dest, kind, size)
    with tarfile.open(fileobj=writer, mode="w|", bufsize=2**20) as tar:
        for path in files:
            rel = path.resolve().relative_to(snap.root).as_posix()
            info = tarfile.TarInfo(rel)
            info.size = path.stat().st_size
            with path.open("rb") as stream:
                tar.addfile(info, stream)
    writer.finish()
    manifest = {"snapshot": snap.manifest["snapshot_id"], "parts": writer.parts}
    with (dest / f"{kind}.json").open("x", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    print(kind, len(files), len(writer.parts), sum(p['size'] for p in writer.parts))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("dest", type=Path)
    p.add_argument("kind", choices=["demo", "full"])
    a = p.parse_args()
    pack(a.root, a.dest, a.kind)
