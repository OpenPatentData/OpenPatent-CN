# 给 AI 客户端接入本地专利库

完成安装后，先用同一可执行文件运行 `openpatent status`，确认版本和 subset。macOS / Linux 用 `command -v openpatent` 获取绝对路径，Windows 用 `where.exe openpatent`。客户端必须能直接启动这台机器上的程序并读取数据目录。

在支持 stdio 的客户端登记一个本地工具。示意配置中的两个绝对路径需要替换成实际值，数据路径指向包含 current.json 的目录。使用默认数据目录时 args 只保留 mcp。

```json
{
  "mcpServers": {
    "openpatent": {
      "command": "/absolute/path/.venv/bin/openpatent",
      "args": ["--data", "/absolute/path/data/full", "mcp"]
    }
  }
}
```

客户端按需启动子进程。终端直接执行 mcp 时它会等待协议输入。无需开放端口或传入模型密钥。查询本身在本地完成，AI 客户端可能按其设置将返回结果发送给模型，注意控制返回内容。

先试一句“确认当前专利数据是否为体验版，查询 2023 年标题含电池的三条记录，用其中一条申请号核对摘要，给出数据版本和申请号。”

| 工具 | 必要参数与常用选项 |
|---|---|
| status | 无参数，先确认范围 |
| applicants | name 至少两个字符，可分页 |
| company | name 全称，credit 可选，可分页 |
| search | keyword、year、ipc 至少一项，可组合、分页 |
| patent | number 为精确申请号、公开号或授权号 |
| trends | start、end 为申请年份，patent_type 可选 |

分页参数 page 从 1 开始，limit 默认 20，最大 100。推荐先取 3–5 条。Skill 见 [SKILL.md](../skills/openpatent/SKILL.md)，也可在支持命令执行的工具中单独使用 CLI。MCP 仅提供上述查询，不暴露下载、SQL、文件写入或导出。
