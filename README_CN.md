<div align="center">

# codex-bridge

**零三方依赖的本地 MCP 服务与 CLI —— 让其他 AI Agent 高效检索、增量读取、盯状态并向本地 OpenAI Codex 会话交接任务。**

[![CI](https://github.com/WWandP/codex-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/WWandP/codex-bridge/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero-10B981.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-6366F1.svg)](LICENSE)

[English](README.md) | **简体中文**

</div>

<p align="center">
  <img src="docs/images/codex_bridge_hero.jpg" alt="codex-bridge 双 Agent 协同工作流" width="100%" />
</p>

## 背景

**OpenAI Codex** 干活能力很顶，但它的**防御性沟通**（动辄“注意：这不代表……也不意味着……”）加上动辄几十 MB 的原始日志，直接读非常费劲。

**核心思路**：让 Codex 专注后台执行，用 **Antigravity (AGY)**、**Claude Code** 或 **Cursor** 当你直截了当的“中转站 / 翻译官”。`codex-bridge` 用零三方依赖的本地 MCP 把两边打通。

## 核心功能与逻辑

```mermaid
flowchart LR
    C[OpenAI Codex<br/>本地 / 远程 SSH] -- "~/.codex/*.jsonl" --> B[codex-bridge<br/>索引 · 过滤 · 压缩]
    B -- "MCP 增量读取" --> H[中转站 Agent<br/>AGY / Claude / Cursor]
    H -- "codex queue 派活" --> C
```

- **清洗与压缩**：自动过滤冗余日志与系统模板，提取分支、commit、改动文件与报错，大幅节省 Token。
- **增量同步**：支持按游标只拉取新增轮次（`only_new`），避免每次追问重复读历史。
- **检索与摘要**：基于本地 SQLite FTS5 秒级全文搜索（支持自定义同义词）与会话摘要沉淀。
- **状态感知与交接**：轻量探测 Codex `running`/`idle` 状态，讨论完结论后通过 `codex queue` 一键派回。

## 快速使用

```bash
git clone https://github.com/WWandP/codex-bridge.git
cd codex-bridge
python3 codex_sessions_mcp.py --status
```

### 接入 MCP 客户端

**Antigravity (`agy`)**
```bash
agy mcp add codex-bridge /usr/bin/python3 /path/to/codex-bridge/codex_sessions_mcp.py
```

**Claude Code**
```bash
claude mcp add codex-bridge -- python3 /path/to/codex-bridge/codex_sessions_mcp.py
```

**Cursor / Windsurf / 通用 `mcp_config.json`**
```json
{
  "mcpServers": {
    "codex-bridge": {
      "command": "python3",
      "args": ["/path/to/codex-bridge/codex_sessions_mcp.py"]
    }
  }
}
```

### 常用命令行

```bash
python3 codex_sessions_mcp.py --session-status latest   # 查看 running/idle 状态与最新 commit
python3 codex_sessions_mcp.py --search "关键词"          # 搜索历史会话
python3 codex_sessions_mcp.py --read latest --last-turns 3
python3 codex_sessions_mcp.py --read latest --export recap.md
```

> 配套的双 Agent 协同 Skill 模板见 [`examples/skill/SKILL.md`](examples/skill/SKILL.md)。

## 贡献者

- [@WWandP](https://github.com/WWandP) — 发起人与维护者
- **Antigravity (Google DeepMind)** — 合作开发与设计协作

## 开源协议

MIT © [WWandP](https://github.com/WWandP)
