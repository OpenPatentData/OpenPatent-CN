# OpenPatent-CN · Offline Chinese patent search and analytics

**Community archive · v0.1.0 · OpenPatent Contributors**

This is a one-time release without ongoing maintenance or support. Forks are welcome. Identify changes and maintainers in your fork and preserve applicable notices. The [data terms](DATA_LICENSE.md) are separate from the software license.

Search Chinese patent snapshots offline through a CLI, Python or a local MCP stdio process. No account, hosted API, model or database server is required. This is a point-in-time release with no update commitment.

Use Python 3.11+ (tested on 3.12) from the source root. Obtain the trusted data attachments separately. Put demo.json and demo.tar under artifacts for the sample, or full.json and all 30 numbered parts for the full snapshot. Find the data under **Releases → v0.1.0 → Assets**. The source archives exclude data. Keep all filenames unchanged. Start with the 106 MB demo. For the full set, keep full.tar.001 through full.tar.030 together. SHA256SUMS lists the data attachments.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install '.[mcp]'
openpatent download --source ./artifacts
openpatent search 电池 --limit 3
openpatent applicants 比亚迪
openpatent company 比亚迪股份有限公司
openpatent trends 2021 2025
```

Use `openpatent patent NUMBER` with an application, publication or grant number from a result. Add --export results.json or --export results.csv to save the current page. For the full set, install with `openpatent download --kind full --source ./artifacts`. An HTTPS release directory may replace the local path. Reserve 65 GB plus any local archives. SHA-256 checks detect corruption. Only install trusted releases.

The CLI reads ~/.openpatent/full before ~/.openpatent/demo. Override with OPENPATENT_DATA or --data before the command. Configure MCP to launch the absolute path to openpatent with arguments --data, the snapshot root containing current.json, and mcp. See [MCP](docs/AI.md).

The sample contains 90,000 source rows selected from five years. It is not representative. The full snapshot has 60,665,849 source rows and 50,397,268 distinct application lifecycles. Observed filing years range from 1985 to 2025. Coverage cutoff and current legal status are unknown. Title search returns source records. Company totals group by application. Never infer validity or ownership from historical grants.

[Apache-2.0 code license](LICENSE) · [Separate data terms](DATA_LICENSE.md) · [中文](README.md)
