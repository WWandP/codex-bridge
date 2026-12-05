<div align="center">

# codex-bridge

**零三方依赖的本地 MCP 服务与 CLI 工具 —— 让其他 AI Agent 高效检索、增量读取、监控状态并向本地 OpenAI Codex 会话交接任务。**

[![CI](https://github.com/WWandP/codex-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/WWandP/codex-bridge/actions/workflows/ci.yml)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/dependencies-zero-10B981.svg)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-6366F1.svg)](LICENSE)

[English](README.md) | **简体中文**

</div>

---

<p align="center">
  <img src="docs/images/hero_comic.jpg" alt="Codex 干活能力不错但防御性沟通太累 — codex-bridge + AGY 帮你翻译成人话" width="100%" />
</p>

## 为什么做 `codex-bridge`？

用过 **OpenAI Codex** 做重度工程的人，大概率都深有共鸣：

- **干活能力确实顶** —— 死磕编译报错、连远程 SSH 跑实验、连续几十轮自己改代码调优，吃苦耐劳不含糊。
- **但“防御性沟通”让人读得太累** —— 明明已经改好了、收益也测出来了，它偏要叠一堆免责甲（*“需要说明的是，这并不代表所有边界场景都成立……也不意味着端到端一定有同等收益……在未做全量回归前不能据此推断……”*），再加上 `~/.codex/sessions/**/*.jsonl` 里动辄 **30–50 MB** 的啰嗦日志。自己读费心费神，直接贴给别的 Agent 又瞬间打爆上下文。

**破局思路：给“干活猛但满嘴免责声明”的 Codex，配一个直截了当说人话的“中转站 / 翻译官”。**

让 **Codex** 专注在后台埋头干苦力，用 **Antigravity (AGY)**、**Claude Code** 或 **Cursor** 站在台前跟你对话——过滤掉防御性废话和日志噪声，直接给你讲清结论、核对代码改动、写复盘文档，拍板下一步后再精准派回 Codex。`codex-bridge` 就是中间那条零依赖的桥梁：

| 直接看 Codex 原始会话的痛点 | `codex-bridge` 的解法 |
| --- | --- |
| 30 MB JSONL 充满系统模板与命令噪声 | 自动剔除模板噪声、工具语义折叠、Head+Tail 预算压缩至 `<60 KB` 干净 XML+YAML |
| 每次追问都要重读整段历史，白烧 Token | **两级增量游标（`only_new=true`）** —— 进程内细粒度水位 + 跨重启 `<prior_digest>` 回退 |
| 只拉最新 1 轮，头部却反复吐出第 1 轮旧报错 | **切片级 `<meta>` 过滤** —— 增量/范围读取时，`tool_activity`、`modified_files`、`commits`、`failed_tools` 自动限定在当前轮次 |
| 远程 SSH 跑完后找不到分支、commit 和改动文件 | 自动解包 `js_repl`/shell 输出，精准提取远程 `branches`、`commits`、`modified_files` |
| 不停切窗口看 Codex 跑完了没 | **`get_session_status`** 只读 JSONL 尾部，毫秒返回 `running`/`idle`、轮次、当前动作与最新 commit（支持可选 `wait_seconds` 短等） |
| 讨论完还得手动复制粘贴回 Codex 窗口 | **`handoff_to_codex`** 通过 `codex queue`（可选 `auto_resume=true` 自动续跑）+ 跨平台剪贴板一键交接 |

---

## 双 Agent 闭环工作流

<details>
<summary>点击展开完整技术架构图</summary>
<p align="center">
  <img src="docs/images/architecture_cn.svg" alt="codex-bridge 技术架构图" width="100%" />
</p>
</details>

```mermaid
sequenceDiagram
    actor 你
    participant Hub as 中转站 Agent (AGY / Claude / Cursor)
    participant Bridge as codex-bridge (MCP)
    participant Codex as OpenAI Codex (本地 / 远程 SSH)

    你->>Hub: “看下 Codex 那边优化跑得怎么样了”
    Hub->>Bridge: get_session_status(session_id="latest")
    Bridge-->>Hub: state: idle, turns: 24, latest_commit: 0b13c03c
    Hub->>Bridge: read_codex_session(only_new=true)
    Bridge-->>Hub: 按本轮过滤的 <meta>（commits/files/errors）+ 仅新增轮次
    Hub-->>你: 5 行精炼结论 + 核对后的代码改动与收益
    你->>Hub: “不错，让它接着跑下一组消融实验”
    Hub->>Bridge: handoff_to_codex(message=..., auto_resume=true)
    Bridge->>Codex: codex queue --thread <id> --resume
    Hub->>Bridge: save_session_digest(...)
```

---

## 快速开始

### 方式一：纯 Python 3.9+ 直接运行（零安装、零依赖）

```bash
git clone https://github.com/WWandP/codex-bridge.git
cd codex-bridge
python3 codex_sessions_mcp.py --status
```

### 方式二：安装为本地 CLI 包

```bash
pip install -e .
# 或者：pipx install .
codex-bridge --status
```

---

## 接入主流 MCP 客户端

### Antigravity (`agy`)

```bash
agy mcp add codex-bridge /usr/bin/python3 /path/to/codex-bridge/codex_sessions_mcp.py
```

### Claude Code

```bash
claude mcp add codex-bridge -- python3 /path/to/codex-bridge/codex_sessions_mcp.py
```

### 通用 `mcp_config.json`（Cursor / Windsurf / Claude Desktop）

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

---

## 9 个 MCP 工具一览

| 工具名 | 作用 |
| --- | --- |
| `list_codex_sessions` | 以紧凑 TOON 表格列出最近会话（支持 `repo_filter` / `host_filter` / `cwd_filter` / `days`） |
| `search_codex_sessions` | SQLite FTS5 trigram 全文检索 + 可选领域同义词扩展 |
| `read_codex_session` | 清洗与预算压缩后的对话读取（支持 `summary`/`conversation`/`full`、`only_new`、`since_turn`、`last_turns`、`turn_start..turn_end`） |
| `search_in_session` | 在单个超长会话内精准定位命中的轮次号与上下文片段 |
| `get_session_status` | 极轻量尾部状态检查：返回 `running`/`idle`、总轮次、最新时间、当前活动、最新 commit，支持可选 `wait_seconds` |
| `list_facets` | 聚合展示仓库、SSH 主机、分支、目录、模型、时间跨度与摘要覆盖率 |
| `save_session_digest` | 将结构化摘要（`summary`、`key_decisions`、`modified_files`、`pitfalls`）持久化到 SQLite |
| `get_session_digests` | 拉取已存摘要用于周报/复盘，或用 `only_missing=true` 找出待补充摘要的会话 |
| `handoff_to_codex` | 通过 `codex queue`（可选 `auto_resume=true`）和/或系统剪贴板把指令回传给指定 Codex 会话 |

---

## 命令行（CLI）快捷用法

```bash
# 查看已索引会话统计、仓库/主机标签与摘要覆盖率
python3 codex_sessions_mcp.py --status

# 轻量查看最新会话的运行状态（running/idle、轮次、最新 commit）
python3 codex_sessions_mcp.py --session-status latest

# 列出最近 10 次会话 / 全文搜索 / 只看最后 3 轮
python3 codex_sessions_mcp.py --list 10
python3 codex_sessions_mcp.py --search "cache bug"
python3 codex_sessions_mcp.py --read latest --last-turns 3

# 导出干净的 Markdown 复盘文档
python3 codex_sessions_mcp.py --read latest --export session_recap.md
```

---

## 环境变量配置

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `CODEX_HOME` | `~/.codex` | 本地 Codex 数据目录 |
| `CODEX_SESSIONS_DB` | `~/.cache/codex-bridge/codex_sessions_index.sqlite` | SQLite 索引文件路径 |
| `CODEX_SYNONYMS_FILE` | `./synonyms.json` | 可选自定义领域同义词表（参考 `synonyms.example.json`） |

---

## 配套 Agent Skill 模板

仓库内置了开箱即用的 [`examples/skill/SKILL.md`](examples/skill/SKILL.md)，可以直接放到你的 Agent Skill 目录里，教它自动串联 `get_session_status` → `read_codex_session(only_new=True)` → 代码核实 → `save_session_digest` → `handoff_to_codex`。

---

## 开发与测试

```bash
python3 tests/test_codex_sessions_mcp.py
```

## 开源协议

MIT © [WWandP](https://github.com/WWandP)
