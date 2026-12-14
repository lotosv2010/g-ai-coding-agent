# 013 知识库检索（RAG）

## 目标

让智能体能查**企业知识库**：模型手里多两个工具 `kb_search`（查原文片段与来源）与 `kb_list`
（列出可用知识库别名），会话里多一个 `/rag` 命令查看配置、手动试检索。

知识库由**阿里云百炼托管**，本地不做切分、embedding 与向量库。

> **实现变更（015）**：接入形态已从进程内工具改为本地 MCP 服务——客户端与业务逻辑在
> `rag/`（`search.py` / `bailian.py`），`servers/rag.py` 只暴露只读的 `kb_search` / `kb_list`，
> 由 `mcps/rag.py` 注册、`rag_enabled` 单独控制（不要求 `mcp_enabled`）。
> 本文的接口事实、字段、错误映射、输出格式与 `/rag` 命令仍然有效；
> 目录、分层、开关矩阵以 `docs/specs/015-rag-mcp-service.md` 为准。

Agent 侧能力范围**只读**：不做文档上传、索引重建与知识库增删；这些写侧动作由 CLI 命令组
`gaca kb` 提供，见 `docs/specs/014-bailian-knowledge-base-admin.md`。

未配置时零网络、零工具、零启动开销：`rag_enabled` 默认关，开关关时既不构造工具也不 import `httpx`。

## 接口事实

用**知识检索服务（agent 驱动）**的 HTTP 接口，不用 OpenAPI `Retrieve`（后者要 AccessKey 签名、
只能单库，且与 agent 里已配好的检索策略脱节）。

```
POST https://{workspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/indices/knowledge/search
Authorization: Bearer <DASHSCOPE_API_KEY>
Content-Type: application/json

{"agent_id": "aid-xxxxxxxxxxxxxxxx", "query": "…"}
```

- 可选字段：`kb_search_configs: [{"id": <pipeline_id>}]`（`id` 必须是该 agent 已绑定的知识库）、
  `agent_version`、`images`。本实现只发前两个中的 `kb_search_configs`（配了别名时）。
- **没有 `top_k` 参数**：TopK、相似度阈值、rerank、最大召回数量都在控制台的检索服务里配。
- 成功响应：

```json
{"code": "Success", "status_code": 200, "status": "SUCCESS", "success": true,
 "message": "success", "request_id": "…",
 "data": {"total": 3, "cost_time": 2629,
          "nodes": [{"score": 0.92, "text": "…",
                     "metadata": {"doc_id": "…", "doc_name": "…", "title": "…",
                                  "hier_title": "…", "content": "…",
                                  "pipeline_id": "…", "workspace_id": "…",
                                  "_id": "…", "_knowledge_type": "document",
                                  "_knowledge_scene": "basic_document_qa"}}]}}
```

- 失败以 `success=false` / `status="ERROR"` / `code` 表达；常见 HTTP 码：`400 InvalidParameter`、
  `401 InvalidApiKey`、`429 THROTTLING.pipelineQPSLimit`（标准版每 10 秒 10 次）。
- 地域：知识库只在华北2（北京，`cn-beijing`）与新加坡可用；endpoint 以 `{workspaceId}` 为子域。
- `metadata` 里 `doc_id / doc_name / title / hier_title / content / pipeline_id / workspace_id` 相对稳定；
  `doc_url`、`page_number`、`image_url` 等按知识库类型可能缺失，**不得假设存在**；
  `_` 前缀字段是内部字段，不拿来做业务判断，也不引用给用户。

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 接入形态 | 本地 MCP 服务 `servers/rag.py`（原为进程内工具，015 变更） | 与 VM / MySQL 等服务同构，工具面与实现解耦；`rag/` 仍可被 CLI 直接复用 |
| 检索接口 | 知识检索服务（`agent_id` + `query`） | 检索策略在控制台配好即可复用；无需 AccessKey 签名 |
| 暴露能力 | `kb_search` + `kb_list`，只读 | 无写权限、无审批负担，与「主开关默认关」的风险模型一致 |
| 客户端依赖 | `httpx`（显式声明在 `pyproject.toml`），`search()` 内延迟 import | 未启用 RAG 的会话不付出 import 成本 |
| 配置来源 | `Settings`（`GAI_*` 环境变量 + `~/.gaca/config.json` / `.gaca/config.json`） | 与 MCP / provider 一套体系，不新增第三套 |
| 默认开关 | `rag_enabled` 默认 `false` | 未配置时不发任何请求 |
| 库的指定方式 | 主用 `agent_id`，可选本地别名 → `pipeline_id` | 别名只为让模型能说「查 XX 库」；别名未知时报错，不静默整库检索 |
| endpoint 地域 | 模板常量固定北京 | 只支持北京/新加坡；要换地域改 `RAG_BASE_URL_TEMPLATE`，不新增易配错的 `rag_base_url` 字段 |

## 分层

```
config ← rag/（只依赖 config + httpx + pydantic；不 import langchain / agents / mcps / cli）
servers/rag.py 是 fastmcp 薄壳，调用 rag/ 的客户端；经 mcps/rag.py 注册、mcps/client.py 连接
cli/{commands,repl,render,kb}.py 只经 rag/ 的公开函数，不 import httpx
```

`rag/` 不 import `deepagents`，不 import `agents`。详见 `docs/specs/015-rag-mcp-service.md`。

## 装配

- 工具经 MCP 工具表并入，**与 `backend` 无关**（`/model` 重建 agent 时自动带上）：

```python
all_tools = [*tools, *(mcp_tools or ())]
system_prompt = _system_prompt(workdir, mcp=bool(mcp_tools), rag=settings.rag_enabled)
```

- `_system_prompt(..., rag=True)` 在 `format()` **之后**追加 `_RAG_SECTION`（避免用户文案里的 `{`
  被当模板占位符）：先检索再回答、引用标文档名与章节、检索不到就说没命中、`_` 前缀字段不引用。
  段落不硬编码工具名——多 MCP 服务时工具名会带 `{server}_` 前缀（`rag_kb_search`）。
- 每次工具调用都重读配置并重建 `RagClient`（`get_settings.cache_clear()` 后取新值）：
  开关关 → 工具返回「未启用」文案；开关开但缺
  `rag_api_key` / `rag_workspace_id` / `rag_agent_id` → 捕获 `RagConfigError` 返回提示
  （只点名缺失字段，消息不含密钥），不抛异常穿出 MCP 边界。改完配置文件无需重启会话。

## 配置

`Settings`（`GAI_*`）与 `GacaConfig`（配置文件，`None` = 未设置）同名字段：

| 字段 | 类型 / 默认 | 说明 |
| --- | --- | --- |
| `rag_enabled` | `bool = False` | 主开关；关时零网络、无工具 |
| `rag_api_key` | `SecretStr \| None` | 百炼 API Key，`Bearer` 鉴权；落盘 0600（Windows 仅只读位） |
| `rag_workspace_id` | `str \| None` | 业务空间 ID，拼 endpoint 子域 |
| `rag_agent_id` | `str \| None` | 知识检索服务实例 ID（`aid-…`） |
| `rag_knowledge_bases` | `dict[str, str] = {}` | 别名 → 知识库 `pipeline_id` |
| `rag_access_key_id` | `str \| None` | 百炼 OpenAPI AccessKey ID；上传 / 重建索引等管理接口才用 |
| `rag_access_key_secret` | `SecretStr \| None` | 百炼 OpenAPI AccessKey Secret；与 `rag_api_key` 同样明文落盘 |
| `rag_timeout_seconds` | `float = 30` | 单次检索超时，可带小数；`<= 0` 回落 30 |

配置文件同样接受 camelCase（`ragEnabled` / `ragApiKey` / `ragWorkspaceId` / `ragAgentId` /
`ragKnowledgeBases` / `ragAccessKeyId` / `ragAccessKeySecret` / `ragTimeoutSeconds`），归一化在
`config/store.py::_KEY_ALIASES`，与 `mcpServers` 同一先例。

AccessKey 两项**只为后续上传文档、重建索引预留**：检索链路（`kb_search` / `/rag`）只用
`rag_api_key` + `rag_workspace_id` + `rag_agent_id`，不读 AccessKey。

常量在 `config/defaults.py`：`RAG_BASE_URL_TEMPLATE`、`RAG_TIMEOUT_SECONDS = 30`、
`RAG_MAX_OUTPUT_CHARS = 6000`（回给模型的总字符上限）。

## 工具

```python
kb_search(query: str, knowledge_base: str | None = None, max_results: int | None = None) -> str
kb_list() -> str
```

- `query` 1–500 字符；`knowledge_base` ≤ 64（本地别名，未配别名时透明）；`max_results` 1–20，
  未传默认 5——只在**本地截断** `nodes`，不发给服务端。
- 检索失败不抛给图：catch `RagError` 后把中文消息作为工具结果返回，会话不崩（与 MCP 软着陆同风格）。
- `kb_list` 不发网络请求；未配别名时说明「留空会检索该检索服务绑定的全部知识库」。
- 输出格式（`format_rag_result`）：首行 `命中 N 条（共 total[，耗时 Nms]）`；每条
  `[i] 文档名 · 章节或标题 · 相似度 X.XX` + 正文；来源字段缺失时省略而不写 `None`；
  总长超 `RAG_MAX_OUTPUT_CHARS` 截断并追加「（已截断，可用更精确的问题重试）」；无命中时
  「没有命中：… 可换个说法重试」。

错误映射（`RagClient.search`，消息可直接展示）：

| 情况 | 消息 |
| --- | --- |
| 空 query | 「检索问题不能为空。」 |
| 未知别名 | 「未知知识库别名「X」；可用别名：…。」（不发网络） |
| `RagConfigError` | 「知识库未配置：缺少 X、Y；写入 `~/.gaca/config.json` 或设置 `GAI_*` 环境变量后重试。」 |
| 401/403 或 `InvalidApiKey` | 「百炼 API Key 无效或缺失，请检查 rag_api_key。」 |
| 429 或 `THROTTLING*` | 按 `Retry-After` 退避重试一次（封顶 2s）；仍失败才返回「知识库限流（标准版每 10 秒 10 次），请稍后重试。」 |
| 其他 `>=400` 或 `success is False` | 「检索失败（HTTP N）：code message」原样带出 |
| 非 JSON 对象响应 | 「检索失败（HTTP N）：响应不是 JSON 对象。」 |
| `httpx.TimeoutException` | 「检索超时（Ns，`:g` 去零），可调大 rag_timeout_seconds 后重试。」 |
| 其他 `httpx.HTTPError` | 「检索失败：…」 |

## 命令 `/rag`

- `/rag`：不发网络，打印开关状态、业务空间 / 检索服务 / endpoint / 超时、别名表；
  未启用时给配置指引；开关开但配置不全时显示「配置不完整」+ 缺失项。
- `/rag <问题>`：用 `RagClient` 直接试检索（`asyncio.to_thread`，不经 Agent 图），
  输出与 `kb_search` 完全一致；异常走 `print_error`，不中断会话。
- `cli/render.py` 的打印函数在函数内 import `format_rag_result`，避免 render 顶层引入 rag 模块。

配置写入入口：`gaca init` 的「知识库」项、配置文件与 `GAI_*` 环境变量；不做 `gaca rag` 命令组，
检索状态与试检索走会话内 `/rag`。写侧生命周期（上传 / 建索引 / 追加 / 删除）在 `gaca kb`，
见 014。

`gaca init` 的知识库项（`cli/wizard.py::_edit_rag`）：

- 首次完整向导在 MCP 开关之后询问；编辑菜单新增「知识库：开/关 · N 个别名」。
- 先问开关；关掉时**只写 `rag_enabled=false`**，其余字段原样保留，下次开回来不用重填。
- 开启后依次问：API Key（不回显，回车沿用）、业务空间 ID、知识检索服务 ID（必填，空值重问）、
  知识库别名（`别名=知识库ID`，回车沿用 / `-` 清空）、AccessKey ID 与 Secret（选填，检索不用）。
- 保存预览多一行 `知识库  开 · <业务空间>`。

## 边界与风险

- 只读：无上传、重建索引、知识库增删（写侧见 014 的 `gaca kb`）；多模态检索（`images`）不做。
- 一个会话一个检索服务（一个 `agent_id`）：要换得改配置重启，不做会话内切换。
- 检索结果不写进 `/memory/notes/`，避免检索噪声污染长期记忆。
- 计费：每次 `kb_search` / `/rag <问题>` 都是一次检索调用，模型可能连续多次调用。
- 别名抖动：别名只影响本地请求体，知识库改名或解绑后要同步改 `rag_knowledge_bases`。

## 验收

1. `uv sync` 成功，`uv run ruff check src` 干净。
2. 未配置：`/rag` 显示「未启用」并给配置指引；`--trace` 下无 `kb_search`；启动无出网请求。
3. 配好四项后 `/rag` 显示业务空间 / 检索服务 / 别名表；`/rag <问题>` 打印命中条数、文档名与分数。
4. 会话里说「查一下公司代码规范」，`--trace` 能看到 `kb_search` 与结果，回答标出文档名。
5. API Key 写错 → `/rag 测试` 提示「百炼 API Key 无效或缺失」，会话不退出；快速连发触发 429 时提示限流文案。
6. 配别名后请求体带 `kb_search_configs`；别名不存在时报「未知知识库别名」，不静默整库检索。
7. 项目级 `.gaca/config.json` 用 camelCase 写 `ragEnabled` / `ragAgentId`，`/rag` 能读到。
8. `gaca init` 编辑菜单进入「知识库」：开启后填 API Key / 业务空间 / 检索服务 ID / 别名，
   保存后 `/rag` 显示新值；关掉再打开，已填字段仍在。

## 相关文件

- `src/g_ai_coding_agent/rag/search.py`：客户端与结果格式化
- `src/g_ai_coding_agent/servers/rag.py`：MCP 服务端（`kb_search` / `kb_list`）
- `src/g_ai_coding_agent/mcps/rag.py`：内置服务的启动描述
- `src/g_ai_coding_agent/config/defaults.py`：`RAG_*` 常量
- `src/g_ai_coding_agent/config/settings.py`、`config/models.py`：字段
- `src/g_ai_coding_agent/config/store.py`：camelCase 归一化
- `src/g_ai_coding_agent/agents/assembly.py`：`_RAG_SECTION`
- `src/g_ai_coding_agent/cli/{commands,repl,render}.py`：`/rag`
- `src/g_ai_coding_agent/cli/wizard.py`：`gaca init` 的知识库项（`_edit_rag`）
- 文档：`docs/requirements.md`（自研 Tools 表）、`docs/pitfalls.md`
