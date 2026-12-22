# OpenPatent-CN · 中国专利离线检索与分析

[English](README_EN.md) · [数据与统计口径](docs/DATA.md) · [AI 接入](docs/AI.md) · [数据使用说明](DATA_LICENSE.md)

**公益归档版 · v0.1.0 · OpenPatent Contributors**

本项目一次性开放，不提供技术支持或后续维护。欢迎 Fork 源码、修复问题和独立发行。请在衍生版本中注明改动、维护者和数据来源，保留适用的许可声明。数据使用条件见 [DATA_LICENSE.md](DATA_LICENSE.md)。

在自己电脑上检索中国专利。一次安装数据后，CLI、Python 和 MCP 共用本地 DuckDB 查询，离线运行。无需账号、API Key、常驻服务或模型。项目不托管查询，不保证持续更新。

| 版本 | 源记录 | 按申请生命周期去重 | 适合 |
|---|---:|---:|---|
| demo | 90,000 | 86,817 | 约 106 MB，先试用和调通 AI |
| full | 60,665,849 | 50,397,268 | 约 56.4 GB，建议留 65 GB 以上安装空间 |

体验版从 2021–2025 年每年取 18,000 行，仅用于演示。全量版观测到的申请年份为 1985–2025，覆盖截止日未知。没有权威的当前法律状态。请勿将历史授权解读为当前有效，未命中也不能证明不存在。

## 下载数据

在 GitHub 仓库的 **Releases → v0.1.0 → Assets** 选择一种数据包。GitHub 自动生成的源码压缩包不包含数据。首次使用建议下载体验版。

- **体验版**　下载 `demo.json` 和 `demo.tar`，放入源码根目录下的 `artifacts/`。
- **完整版**　下载 `full.json` 和 `full.tar.001` 到 `full.tar.030`，放入同一目录。保留原文件名，无需逐卷解压。
- **校验**　可用 `SHA256SUMS` 核对附件。安装程序还会根据 JSON 清单校验每一卷。请从可信来源获取清单和数据。

## 从源码开始

在项目根目录使用 Python 3.11+，推荐 3.12。以下为 macOS / Linux 示例。Windows 使用 `.venv\Scripts\Activate.ps1` 激活环境。

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install '.[mcp]'
openpatent download --source ./artifacts
openpatent status
openpatent search 机器人 --limit 3
```

不需要 AI 时可改用 `python -m pip install .`。数据附件独立于 Git。上例假设已把 `demo.json` 和 `demo.tar` 放入 artifacts 目录。也可将 --source 换成可信的 HTTPS 附件目录。

安装全量版使用 `openpatent download --kind full --source ./artifacts`，该目录需包含 full.json 和全部 full.tar.NNN。程序流式拼接并校验 SHA-256，失败时清理临时文件，重试会从头读取。若保留本地分卷，额外预留约 57 GB。

默认优先读取 ~/.openpatent/full，其次 ~/.openpatent/demo。指定其他位置用 `openpatent --data /path/to/full status`，或设置 OPENPATENT_DATA。--data 放在子命令之前。安装时使用 --data 指定新的空白路径，已有目录不会被覆盖。

## 查询与导出

```sh
openpatent applicants 比亚迪 --limit 5
openpatent company 比亚迪股份有限公司 --limit 10
openpatent search 电池 --year 2023 --ipc H01 --limit 10
openpatent trends 2021 2025
openpatent search 润滑 --page 1 --limit 50 --export result.csv
openpatent search 电池 --export result.json
```

复制检索返回的申请号、公开号或授权号，执行 `openpatent patent "号码"`。输出默认是 JSON。CSV 导出当前页明细，JSON 同时保留统计和来源。默认每页 20 条，最多 100 条。标题检索按原始记录返回，企业组合按申请去重。全量检索可能需要数秒或更久。

Python 示例见 [examples/query.py](examples/query.py)，数据处理流程见 [构建说明](docs/BUILD.md)。代码采用 [Apache-2.0](LICENSE)，数据使用条件单列。
