# OpenPatent-CN

- Independent offline Python project. All reads go through openpatent.query.Patents. Keep MCP on stdio and share CLI semantics.
- Use an isolated Python 3.12 environment. Install with `python -m pip install -e '.[mcp]'`. Run `python -m unittest discover -s tests` and `python tests/mcp_smoke.py data/demo`. See docs/BUILD.md.
- Treat imported snapshots as immutable. Use new directories for builds and restores. Never include local datasets, artifacts, environment files, machine paths or real query output in Git.
- No remote or publication without explicit owner acceptance. Code and data terms are separate.
