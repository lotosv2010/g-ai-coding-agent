# 015 知识库检索迁入 `rag/` 并封装为本地 MCP 服务

## 目标

把知识库能力从「进程内工具」改成**本地 fastmcp 服务**：

- `rag/` 成为百炼业务库（检索客户端 + 管理客户端），只依赖 `config`，不依赖 langchain，
  被 `servers/rag.py`、`cli/` 复用。
- `servers/rag.py` 是 fastmcp 薄壳（stdio），只暴露只读的 `kb_search` / `kb_list`。
- `mcps/rag.py` 只负责把 `Settings` 翻译成一条 stdio 启动描述，接入仍走通用的
  `mcps/client.py::load_mcp_tools()`。
- 删除进程内工具层：`tools/rag.py` 的 `build_rag_tools` 与 `agents/assembly.py` 的
  `_rag_tools` 一并删除，`kb_search` / `kb_list` 只经 MCP 提供，不再有两条通路。
- `/rag` 与 `gaca kb` 仍直连 `rag/` 的客户端，不拉起 MCP 子进程（保持轻量、可单独排障）。

检索接口本身没有变（`agent_id` + `query`、无 `top_k`、错误映射等），仍以
`docs/specs/013-rag-knowledge-base.md` 的「接口事实」与「错误映射」为准。本文只描述形态变化。

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 目录 | 新建 `rag/` 包：`errors.py` / `search.py` / `bailian.py` | 检索与管理共享同一个业务域，但都不该挂在 `tools/`（工具层只放 LangChain `@tool`） |
| 服务端 | `servers/rag.py` 薄壳，FastMCP 实例不进 `rag/` | `rag/` 要能被 CLI 复用；把 MCP 实例塞进库里会让 CLI 付 fastmcp 的 import 与生命周期成本 |
| 能力边界 | MCP 只读：`kb_search` / `kb_list` | 写侧（上传、建索引、删除）破坏性大，只留在 `gaca kb` 的显式命令里 |
| 旧通路 | 彻底删除 `build_rag_tools` | 两条通路会出现「MCP 前缀 / 无前缀」两套工具名，提示词与调试都要分叉 |
| 配置注入 | 按白名单透传 `GAI_RAG_*` 环境变量 + `--project-root <项目根>` + 显式 `cwd` | 子进程的标准环境只有白名单；配置文件路径跟着项目根走；显式 `cwd` 避免在状态目录下多建 `<state>/mcp/rag` 空目录 |
| 开关 | `rag_enabled` 独立于 `mcp_enabled` | 只想要知识库的用户不该被迫打开第三方 MCP 总开关 |
| 启动方式 | `sys.executable -m g_ai_coding_agent.servers.rag`，不注册 console script | 不用重新安装即可生效；避免多一个入口名 |
| 工具命名 | 沿用 `kb_search` / `kb_list`；多服务时由 `MCPConfigTransport` 加 `rag_` 前缀 | 不引入自定义改名，提示词里不硬编码工具名 |

## 开关矩阵

| `rag_enabled` | `mcp_enabled` | 结果 |
| --- | --- | --- |
| false | false | 无 MCP 进程、无工具、无网络（维持 013 的零开销承诺） |
| false | true | 只连 `mcpServers` 里配置的服务 |
| true | false | 只连内置 `rag` 服务：`kb_search` / `kb_list` 可用 |
| true | true | 内置 `rag` + `mcpServers` 全部 |

- 内置服务不受 `mcp_enabled` 控制。
- `mcpServers` 里已有同名 `rag` 条目时**以用户配置为准**（可用于指向远程或自定义启动方式）。
- `gaca mcp list` 不显示内置服务，`rag_enabled` 为真时补一行说明。

## 分层

```
config ← rag ← servers/rag.py
config ← mcps/rag.py（只产启动描述）← mcps/client.py
cli/{repl,render,kb,wizard}.py → rag
```

- `rag/` 不 import langchain / deepagents / agents / mcps / cli。
- `servers/rag.py` 只 import `rag` 与 fastmcp，不 import `agents`、`cli`。
- `mcps/` 只 import `config`；`mcps/rag.py` 不 import `servers`（子进程用 `-m` 拉起，无静态依赖）。

## 包结构

```
src/g_ai_coding_agent/rag/
  __init__.py     # 只导出检索侧公开符号（与 tools/__init__.py 同一先例，不导出 bailian）
  errors.py       # RagError / RagConfigError
  search.py       # RagNode / RagResult / RagClient / build_rag_client / format_rag_result + 私有解析函数
  bailian.py      # 从 tools/bailian.py 整体搬迁（SDK 仍延迟 import）
```

- `search.py` 保留 `RAG_SEARCH_PATH`、`DEFAULT_MAX_RESULTS`；`search()` 内 `import httpx`
  的延迟导入不变。
- 不搬 `KbSearchInput`（只有旧工具用）与 `build_rag_tools`。
- 常量留在 `config/defaults.py`：`config/settings.py` 要用 `RAG_TIMEOUT_SECONDS`，
  搬进 `rag/` 会造出 `config → rag` 的反向依赖。

## 服务端 `servers/rag.py`

```python
mcp = FastMCP("rag", instructions="企业知识库检索（只读）：查文档原文片段与来源。")

@mcp.tool(name="kb_search")
def kb_search(query: str, knowledge_base: str | None = None,
              max_results: int | None = None) -> str: ...

@mcp.tool(name="kb_list")
def kb_list() -> str: ...

def main(argv: list[str] | None = None) -> None:
    ...  # argparse 只解析 --project-root → set_project_root() → get_settings.cache_clear()
    mcp.run(transport="stdio", show_banner=False)
```

要点：

- 入参约束（`query` 1–500、`max_results` 1–20）用 `Annotated[..., Field(...)]` 表达，
  fastmcp 据此生成 inputSchema。
- 客户端不缓存：每次工具调用都 `get_settings.cache_clear()` 后重建 `RagClient`，
  `/rag` 与 MCP 工具因此总看同一份磁盘状态（改完 `~/.gaca/config.json` 无需重启会话）。
  `httpx` 连接池在 `rag/search.py` 内按进程复用，重建客户端不付连接成本。
- 检索限流（429 / `code` 以 `THROTTLING` 开头）时按 `Retry-After` 退避重试一次，
  等待封顶 2s（`RETRY_MAX_SECONDS`）；仍失败才报限流文案。
- 错误软着陆：catch `RagError`（含 `RagConfigError`）→ `return str(exc)`，不抛异常穿出 MCP 边界。
- **`show_banner=False` 是硬要求**：`log_server_banner()` 会查新版本并发网络请求，且走 Rich 输出。
- **stdout 是 JSON-RPC 通道**：服务端不得 `print`；日志只走 `logging`（默认 stderr）。
- `--project-root` 缺省 `None`（不调用 `set_project_root`，回落到当前目录）；
  未知参数只 `logging.warning` 后继续，避免版本错配时表现为「Connection closed」。
- `pyproject.toml` 不加 console script；`servers/__init__.py` 保持空（`-m` 只需要包）。

## 注册 `mcps/rag.py`

```python
SERVER_NAME = "rag"
ENV_KEYS = (  # 显式白名单，不用前缀匹配
    "GAI_RAG_ENABLED", "GAI_RAG_API_KEY", "GAI_RAG_WORKSPACE_ID",
    "GAI_RAG_AGENT_ID", "GAI_RAG_KNOWLEDGE_BASES", "GAI_RAG_TIMEOUT_SECONDS",
)

def rag_server_spec(settings: Settings, *, project_root: Path) -> dict[str, Any] | None:
    if not settings.rag_enabled:
        return None
    wanted = {key.upper() for key in ENV_KEYS}
    env = {key: value for key, value in os.environ.items() if key.upper() in wanted}
    env.setdefault("PYTHONUTF8", "1")
    return {
        "command": sys.executable,
        "args": ["-m", "g_ai_coding_agent.servers.rag", "--project-root", str(project_root)],
        "env": env,
        "cwd": str(project_root),
    }
```

- 白名单而不是 `GAI_RAG_` 前缀：只读子进程用不到 AccessKey 与文档类目
  （`GAI_RAG_ACCESS_KEY_SECRET` / `GAI_RAG_CATEGORY_ID`），不把无关密钥带进第二份环境。
- 显式 `cwd`：`_with_default_cwd()` 只给缺 `cwd` 的 stdio 服务补 `state_dir/mcp/<name>`，
  这里给了就跳过，不在状态目录下留空目录。
- 配置文件层面的配置不进 `env`：子进程经 `--project-root` 自己读，避免密钥重复落盘。

`mcps/client.py::load_mcp_tools()` 改动（最小侵入）：

```python
own = rag_server_spec(settings, project_root=project_root or Path.cwd())
servers = dict(settings.mcp_servers or {}) if settings.mcp_enabled else {}
if own and SERVER_NAME not in servers:      # 用户同名配置优先
    servers[SERVER_NAME] = own
if not servers:
    return McpToolHandle(error="MCP 已启用，但还没有配置任何服务（运行 `gaca mcp add` 添加）。"
                         if settings.mcp_enabled else None)
servers = _with_default_cwd(servers, state_dir)
...
```

`load_mcp_tools` 新增 `project_root: Path | None = None` 关键字参数，`cli/repl.py` 传
`paths.project_root`。

## 工具契约

| 工具 | 入参 | 输出 |
| --- | --- | --- |
| `kb_search` | `query`（1–500）、`knowledge_base`（≤64，本地别名）、`max_results`（1–20，默认 5） | `format_rag_result()` 的文本：首行 `命中 N 条（共 total[，耗时 Nms]）`，每条 `[i] 文档名 · 章节或标题 · 相似度 X.XX` + 正文；超 `RAG_MAX_OUTPUT_CHARS` 截断 |
| `kb_list` | 无 | 别名表；未配别名时说明「留空会检索该检索服务绑定的全部知识库」 |

错误映射与 013 一致：空 query、未知别名、缺配置、401/403、429、其他 `>=400`、
非 JSON 响应、超时、其他 `httpx.HTTPError`。全部以文本返回，不抛异常。

`max_results` 只在本地截断 `nodes`，不发给服务端（接口没有 `top_k`）。

## 连带改动

| 文件 | 改动 |
| --- | --- |
| `tools/rag.py`、`tools/bailian.py` | 删除，内容迁入 `rag/` |
| `tools/__init__.py` | 去掉 rag 的全部导出，只留 memory |
| `agents/assembly.py` | 删 `build_rag_tools` import 与 `_rag_tools`；`all_tools = [*tools, *(mcp_tools or ())]`；`_system_prompt(..., rag=settings.rag_enabled)`；`_RAG_SECTION` 不硬编码工具名 |
| `cli/repl.py` | import 改 `g_ai_coding_agent.rag`；`load_mcp_tools(..., project_root=paths.project_root)` |
| `cli/render.py` | `print_rag_status` 补一行「工具经本地 MCP 服务 rag 提供」；TYPE_CHECKING / 函数内 import 改 `rag` |
| `cli/kb.py` | 改 `from g_ai_coding_agent.rag.bailian import ...` |
| `cli/wizard.py` | `_edit_rag` 开启后提示「每个会话会拉起一个 Python 子进程」 |
| `cli/mcp.py` | `list` 在 `rag_enabled` 时补一行内置服务说明 |
| `config/*` | 不改（`rag_*` 字段与常量沿用） |

## 边界与风险

- 每个会话多一个 Python 子进程（约 1–3s 启动），已在 spinner 期间执行；不做按需启动优化。
- 子进程读不到配置的表现是工具返回「知识库未配置」：`--project-root` 与白名单环境变量
  透传必须同时覆盖。
- `get_settings()` 是 `lru_cache` 单例：`main()` 里必须**先** `set_project_root()` **再**
  `cache_clear()`（与 `cli/main.py::_prepare` 同序）。每次工具调用前也 `cache_clear()`，
  让配置改动即时生效。
- `rag/search.py` 持有一个进程级 `httpx.Client`（`atexit` 关闭），超时按请求覆盖：
  同一服务的多次检索复用 TLS 连接，不随 `RagClient` 重建而重建。
- `mcp_enabled=false` 时整张 `mcpServers` 都不生效（包括用户自定义的同名 `rag`）：
  总开关的语义是「不拉起任何第三方服务」，内置 `rag` 仍由 `rag_enabled` 单独控制。
- `gaca mcp list/get` 会打印服务配置，输出前经 `cli/redact.py` 遮罩 API Key、
  请求头与 URL 查询串；完整值以配置文件为准。
- 服务端进程崩溃的表现是客户端报 `MCPError: Connection closed`；`_REASON_HINTS`
  已给出排查提示，无需额外处理。

## 验收

1. `uv sync` 成功；`uv run ruff check src` 干净；`uv run mypy` 无新增错误。
2. `ragEnabled=false`：`/rag` 显示未启用；`/mcp` 无服务；启动无新增进程、无出网请求。
3. `ragEnabled=true`、`mcpEnabled=false`：`/mcp` 显示 `rag` 与其两个工具；
   `--trace` 下模型能调用 `kb_search` 并拿到片段。
4. 同时配置其他 MCP 服务：工具名变为 `rag_kb_search` 等前缀形式，仍可调用；
   `_RAG_SECTION` 中没有硬编码工具名。
5. API Key 写错：`kb_search` 返回「百炼 API Key 无效或缺失」，会话不退出；
   连续调用触发限流时先退避重试一次，仍失败才返回限流文案。
6. 项目级 `.gaca/config.json`（camelCase `ragEnabled`）在 `-w` 指定目录下能被服务端读到。
7. `uv run python scripts/check_rag_mcp.py --project-root .` 通过：工具清单为
   `kb_list` / `kb_search`，`query` 的 `minLength/maxLength` 与 `max_results` 的
   `minimum/maximum` 与本文一致，`kb_list` 有文本响应；未启用时脚本直接返回 0。
   该脚本同时覆盖「stdout 无任何非协议输出」——协议对话成功即证明没有污染。
8. `gaca mcp get <name>` / `gaca mcp list` 对 API Key、`Authorization` 头、`?key=`
   查询串显示为 `abcd…wxyz` 或 `***`，不出现完整值。
9. `grep -rn "build_rag_tools\|tools\.rag\|tools\.bailian" src/` 无命中（`rag/` 内文档串除外）。

## 相关文件

- `src/g_ai_coding_agent/rag/{__init__,errors,search,bailian}.py`
- `src/g_ai_coding_agent/servers/rag.py`、`src/g_ai_coding_agent/mcps/rag.py`
- `src/g_ai_coding_agent/mcps/client.py`：`load_mcp_tools` 接纳内置服务
- `src/g_ai_coding_agent/agents/assembly.py`：删除进程内工具与提示词调整
- `src/g_ai_coding_agent/cli/{repl,render,kb,mcp,wizard,redact}.py`
- `scripts/check_rag_mcp.py`：协议与 schema 冒烟检查
- 文档：`docs/specs/003-mcp-services.md`、`013`、`014`、`docs/pitfalls.md`、`README.md`、`CLAUDE.md`
