# 本地构建与检查

一般查询直接安装已有快照。只有维护者需要运行下列步骤。使用 Python 3.12，在源码根目录激活独立虚拟环境，运行 `python -m pip install -e '.[mcp]'`。数据、缓存和构建输出均不得放入源码包。

## 自有数据转为独立快照

准备满足[字段说明](DATA.md)的 CSV。选择一个新的输出目录和快照名。不要将输出指向已有快照或其他项目。转换器不会修改 CSV。成功后更新该输出根目录的 current.json。

```sh
python scripts/build_patent_warehouse.py --source input.csv --warehouse-root data/custom --snapshot-id custom-v1
python scripts/build_patent_search_catalog.py --warehouse-root data/custom
openpatent --data data/custom status
```

默认使用完整来源及输出哈希。仅用于试验的 --bounded-source-fingerprint 和 --skip-output-hashes 不应用于正式快照。若中途停止，保留暂存目录，用同一输入和参数重试。缓存索引独立于 Parquet 文件。首次构建全量库必须预留足够的输入、输出及临时排序空间。

## 打包与验证

```sh
python -m unittest discover -s tests
python scripts/pack.py data/demo artifacts demo
python scripts/pack.py data/full artifacts full
openpatent --data data/recovered download --source artifacts --kind full
python tests/mcp_smoke.py data/recovered
```

上例要求事先有对应的快照，artifacts 中不得存在同名分卷。打包只包含 current.json、快照清单、清单列出的 Parquet 和可选索引。full.tar.001 开始的文件为同一 tar 流的连续片段，单卷最多 1800 MiB。各版本 JSON 中有按顺序排列的卷名、字节数及 SHA-256。demo.tar 可直接解包至新目录。校验值仅用于检测内容变化，清单应通过可信渠道获得。

MCP 验证脚本针对随附中国专利数据，分别对两个版本运行。若换成自己的数据，请选择样本中确实存在的企业、年份和标题。构建 Python wheel 可使用 `uv build --wheel`。
