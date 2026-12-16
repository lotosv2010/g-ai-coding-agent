# 已知坑

编码过程中踩过的非显而易见问题，按主题记录。项目规则见 `CLAUDE.md`，项目要求见 `docs/requirements.md`。

## 常用命令

```bash
uv sync                                  # 安装依赖
uv run gaca --help                        # CLI 入口
uv run pytest -q                         # 测试
uv run ruff check src tests              # 静态检查
uv run python scripts/check_rag_mcp.py --project-root .   # RAG MCP 契约检查
```

## deepagents

- `create_deep_agent(permissions=...)` 与 `FilesystemMiddleware(permissions=...)` 都接受权限参数；
  两边都传且值不相等时才抛 `ValueError`。本项目只在 `create_deep_agent` 一处传，避免重复。
- 自定义执行后端继承 `BaseSandbox`，只需实现 `execute()` / `upload_files()` / `download_files()` / `id`；其余文件操作都由 `execute()` 派生。
- 执行后端（实现 `SandboxBackendProtocol`、支持执行）叠加 `permissions` 时，`FilesystemMiddleware._set_permissions()`
  要求所有权限路径都落在 `CompositeBackend` 的路由前缀内，否则直接抛 `NotImplementedError`。默认的会话库
  deny 规则必然触发，因此不能「只替换 backend」：需用 `CompositeBackend` 把受保护路径路由到非执行后端，
  或把权限规则限定在路由前缀内。
- 版本约束（按 `.venv` 内 0.7.46 源码核验；升级前逐条确认）：
  - backend 参数必须传**实例**：工厂函数在 **0.7** 已移除。
  - `FilesystemMiddleware(_permissions=...)` 自 **0.7.31** 弃用、**0.9.0** 移除；当前锁 `<0.8` 安全，升 0.9 前必须改。
  - `create_deep_agent(model=None)` 自 **0.5.3** 弃用、**1.0.0** 移除；本项目始终显式传模型实例，无风险。
  - `BASE_AGENT_PROMPT` 自 **0.7.0** 弃用、**0.9.0** 移除。

## LangGraph / 会话

- `stream_mode=["messages", "tools"]` 时每项是 `(mode, payload)`；`messages` 流里同时有 `ToolMessage`（含子 agent
  的最终结果）、中间件节点输出与收尾重放，必须三重过滤：`isinstance(chunk, AIMessageChunk)` +
  `meta["langgraph_node"] == "model"` + `"|" not in meta["langgraph_checkpoint_ns"]`。
- 每轮末尾会有一条 `content == ""` 的收尾 chunk，不跳过就多一个空行。
- `tools` 流的 `tool-error` 事件**不带** `tool_name`，只能靠 `tool_call_id` 关联 `tool-started` 时记下的名字。
- 失败后 thread 的 head 可能带 `next`（工具调用没执行完）。此时**不能**分叉回 `parent_config`：历史里会留下
  没有结果的工具调用，OpenAI / Anthropic 直接 400。正确做法是 `astream(None, config)` 把挂起节点跑完；
  只有续接本身失败才 fork。
- 不分叉直接从 head 续发，会把上一轮失败的那条 `HumanMessage` 和新的那条一起送给模型。
- `aupdate_state(RemoveMessage(...))` 不能当回滚用：目标检查点没有该消息 id 时抛
  `ValueError: Attempting to delete a message with an ID that doesn't exist`。
- `AsyncSqliteSaver.from_conn_string` 是 `@asynccontextmanager`，没有 `aclose()`；必须用
  `async with` / `AsyncExitStack` 关闭，否则 Windows 上残留 aiosqlite 线程、进程退出挂起。`setup()` 幂等。
- `aiosqlite` 默认 legacy 事务模式，每次写都要显式 `commit()`，否则同进程内查不到。
- saver 绑定创建时的事件循环；`asyncio.run(run_repl())` 只跑一次，不要在里层再 `asyncio.run`。
- `/model` 重建 agent 必须复用同一个 saver；新建 saver 会连接泄漏。
- langchain-core 1.9 起 `RunnableWithMessageHistory` / `BaseChatMessageHistory` 标记弃用（2.0 移除），
  `FileChatMessageHistory` 所在的 `langchain-community` 已 sunset，不要再引入。
- `FilesystemBackend(virtual_mode=True)` 把 `/` 当工作区根：`..` 抛 `ValueError: Path traversal not allowed`，
  `/etc/passwd` 这类绝对路径被映射进工作区而读不到宿主文件；`virtual_mode=False` 则形同全盘放开。
- `FilesystemBackend` 不实现 `SandboxBackendProtocol`，`execute` 工具仍会出现在工具列表里，
  调用时返回 `Execution not available`。
- `FilesystemPermission` 的 deny 规则里，首段含通配符的路径（如 `/sessions.db*`）会被
  `_wildcard_delete_overlap` 视为「可匹配任意位置」，从而拦掉**所有**目录递归删除。
  需要保护单个文件时列精确文件名，不要用通配符。
- 写假模型做离线验证时，`AIMessage` 的 `id` 必须每轮唯一。`add_messages` 按 id 覆盖而非追加，
  固定 id 会让历史里每条 AI 回复都被新回复替换（表现为「状态里只有一条 AI 消息、条数不增长」）。

## 记忆

- `MemoryMiddleware.system_prompt` 走 `str.format`：除 `{agent_memory}` 外的 `{` 必须转义为 `{{`，否则渲染时 `KeyError`。
- 要替换内置 `MemoryMiddleware`，自定义类必须让 `name` 返回 `"MemoryMiddleware"`；并且要**同时**传
  `memory=sources`，否则自定义中间件落不到 prompt-caching 之后的尾部槽位。
- `_format_agent_memory` / `_strip_html_comments` / `MemoryState` 是 deepagents 私有 API；版本锁 `<0.8`，升级前逐条核对。
- `memory_contents` 是按 thread 缓存的私有 state：`/model` 重建不重读，`/new` 或重启才重读。
  会话内改完 `MEMORY.md` 当轮看不到新内容，属预期行为。
- 记忆文件必须 UTF-8；UTF-8 BOM 在格式化时剥离，非 UTF-8 由 `before_agent` 包装降级为「本轮无记忆」。
- HTML 注释不会进入模型，模板里的作者说明是安全的（代码块与行内代码里的 `<!--` 例外，按字面保留）。
- 记忆经 `CompositeBackend` 提供：虚拟根 `/` 是工作区，`/memory/`、`/global-memory/` 是路由到宿主目录的虚拟目录。
  上游 `CompositeBackend.ls("/")` 会把每个路由前缀当成根下的一项，智能体因此以为工作区里真有 `memory/`、
  `global-memory/` 两个目录；`assembly._WorkspaceBackend` 覆写 `ls`/`als`，在根路径只列默认后端，路由本身
  仍按虚拟路径可读写。`glob` / `grep` 不受影响，仍会扫到笔记内容。
- `CompositeBackend.routes` 的键必须带结尾 `/`；前缀匹配按最长路由优先，非路由路径落到 `default`。
- 记忆与权限只在 `backend is None`（默认装配）时叠加；显式传 backend 的调用方拿不到 `/memory/` 路由。
- `remember` 直写宿主文件、绕过 backend 权限；因此它固定绑到**项目**记忆目录，不提供写全局层的入口。
- 全局 `SOUL.md` 只读靠 `FilesystemPermission(deny, paths=["/global-memory/SOUL.md"])`，必须写**精确文件名**；
  写成通配符会触发上一条「拦掉所有目录删除」。同理，权限路径必须落在某个路由前缀内。
- 状态与记忆都在 `~/.gaca/projects/<key>/` 下，清理工作区不会丢；反过来清理项目状态目录才会丢历史。
  `project_key` 不做连续 `-` 折叠，形如 `D--github-g-ai-coding-agent`；不同路径清洗后可能撞名并共享状态目录。
- 笔记按**本地日期**命名；REPL 跨零点后 `/new`，注入的笔记路径可能过期，但 `remember` 始终按真实日期写入。

## 技能

- 技能列表按 **thread 缓存**在 state 的 `skills_metadata`，由 `SkillsMiddleware.before_agent` 写入。
  会话内新建或改动技能**不会**自动生效；`/skills reload` 必须调
  `aupdate_state(config, {"skills_metadata": None})` 把缓存清掉，下一轮 `before_agent` 才重扫。
- 源目录不存在会 `backend.ls()` 返回 `path_not_found`，然后把错误写进系统提示的
  `<skill_load_warnings>`。`resolve_runtime_paths()` 因此预建 `~/.gaca/skills` 与 `.gaca/skills`，
  否则每次启动都刷警告。这不违反「工作区不预建目录」——两个都在 `~/.gaca` 与 `.gaca/` 下。
- `/skills` 命令不能读图状态：新会话第一次发言之前 `skills_metadata` 是空的，会显示「未加载」。
  直接调 `deepagents.middleware.skills._list_skills_with_errors(backend, source_path)` 才是与模型
  看到的一致；它是私有 API，版本锁 `<0.8`，升级前核对。
- `create_deep_agent(skills=...)` 只接受 `list[str]`，而 `SkillsMiddleware` 内部支持
  `(path, label)` 元组。要显示来源标签就得自己包一层，别指望传进 `create_deep_agent`。
- 技能名 1–64 字符、仅小写字母/数字/连字符、必须与父目录同名。不合法只 warning 跳过，不报错——
  表现为「技能没出现」，不会告诉你哪里写错。
- **YAML frontmatter 的 `description` 含 ASCII 冒号加空格（`: `）时必须加引号**，否则是非法 YAML，
  `Skill at … failed metadata parse or name validation; skipping`。中文全角冒号不受影响。
- `_WorkspaceBackend.ls("/")` / `als("/")` 只列 default 后端，新增的 `/skills/*` 路由因此不会出现在
  工作区根列表里，无需额外处理。
- SKILL.md 的 frontmatter 支持 `metadata.include_tools`：读到该技能后才向模型披露对应工具。
  当前未使用，将来按技能收窄 MCP 工具面时从这里入手。

## 子 Agent

- deepagents 判断是否继承父工具用的是 **`"tools" in spec`**，不是 `spec.get("tools")` 是否为
  None。想让子 Agent 继承全部工具，必须**完全不写** `tools` 键；写 `tools: null` 或
  `tools: []` 都会切断继承。本项目的 `tools: []` 是「非内置工具清空」，与「继承」不同。
- `FilesystemMiddleware` 与 `tools` 是两条独立通道：只声明 `remember` 这类非内置工具时，
  子 Agent 仍拿到全量文件工具。要收窄文件工具，得在 spec 的 `middleware` 里放一个替换件；
  框架在 `_apply_custom_middleware` 里按中间件的 `.name` 找到父 `FilesystemMiddleware` 并换掉。
- 替换件**必须显式传 `backend`**：`FilesystemMiddleware` 不是 `BackendConsumer`，不会从
  `create_deep_agent(backend=...)` 继承后端。忘了传就是空后端。
- 替换件**不要传 `permissions`**：父中间件有规则时框架会自己 `_with_permissions` 复制；传一份
  不同的非空规则会直接抛 `ValueError`。
- `FilesystemMiddleware(tools=...)` 的列表**必须含 `read_file`**，否则构造抛 `ValueError`。
  `load_subagent_specs` 会自动补齐，别在别处再拼一份裸列表。
- 子 Agent **不继承技能**（非 fork 模式只传 `system_prompt` 与工具），也**不继承父的自定义
  中间件**——`GacaMemoryMiddleware` 只在主 Agent 上。
- `general-purpose` 是 deepagents 自动注入的保留名：写同名 spec 会**抑制**默认 GP，而不是覆盖。
  本项目直接拒绝该名字。
- 子 Agent 定义在构图时编译，会话内改 `.md` 不生效；`/agents` 读的是 `AgentBundle` 的快照。
  改完重启或 `/model` 重建。
- `tools: execute` 在 `GAI_EXECUTOR=off` 时不起作用：那时后端没有执行能力，工具被过滤掉，
  子 Agent 只剩文件工具，不会报错。
- 与技能同一条 YAML 坑：`description` 含 ASCII 冒号加空格时必须加引号。

## fastmcp / MCP

- 第三方托管 MCP 需要 `fastmcp.Client(transport, mode="legacy")`，否则会卡在协议协商。
- LangChain 侧用 `langchain.mcp.MCPAdapter`（来自 `langchain[mcp]` extra），不是 `langchain-mcp-adapters`。
- 带鉴权头的远程 MCP 用 `StreamableHttpTransport(url, headers={...})`。
- `npx @scope/pkg@latest` 每次启动都要访问 npm registry（`@latest` 要解析版本），内网源不通、
  离线或冷缓存首发下载时，子进程会在 initialize 之前退出，表现为 `MCPError: Connection closed`。
  `mcps/client.py` 因此对这类文案自动重连（最多 3 轮、1s/2s 退避）：整连抛异常与「个别后端失败、
  其余照常返回」两条路径都会重试，重连时关掉上一轮的 adapter 不留孤儿进程。
  配置错误（`Client failed to connect: [WinError 2]`）不重试，否则每个写错的服务都白等两轮。
- 多服务合成 `MCPConfigTransport` 时，`fastmcp.server.providers.proxy` 对每个已连接后端打一条
  INFO「Proxy detected connected client…」，是噪音不是错误。`mcps/client.py` 连上前把该 logger
  提到 WARNING；真正的失败仍以 `MCPError` 异常抛出。
- 连不上的后端由 `fastmcp.client.transports.config` 打一条 `warning` 且带 `exc_info=True`，
  多服务时整屏 Rich traceback。`mcps/client.py` 用 `_ConnectFailureCollector` 过滤器拦下，
  只保留「服务名 + 最内层异常文案」写入 `McpToolHandle.failed`；`__cause__` 链里的
  `ExceptionGroup` 文本是「unhandled errors in a TaskGroup」，真正的原因要取 `.exceptions[-1]`。
- GitHub 托管 MCP（`https://api.githubcopilot.com/mcp/`）返回 `401 unauthorized: token authentication failed`
  时先数 token 长度：fine-grained PAT 是 `github_pat_` + 22 + `_` + 59（约 93 字符），
  被截断的 token 也能通过配置校验，只有真连时才炸。客户端只表现为 `MCPError: Server returned an error response`。
- `FastMCP.run()` 默认打印 banner，且 `log_server_banner()` 会调 `check_for_newer_version()` **发网络请求**；
  stdio 服务端必须 `show_banner=False`（`servers/rag.py`）。
- stdio 子进程的环境变量是「白名单 + 显式 `env`」（`get_default_environment() | server.env`），
  `PATH` / `HOME` 会继承，自定义变量不会。内置服务按**显式白名单**透传（`mcps/rag.py::ENV_KEYS`），
  不要用 `GAI_` 前缀全量带：前缀会把 AccessKey 一起送进只读子进程。
  漏掉的键在子进程里就是空值，`get_settings()` 只能读到配置文件。
- stdio 的 **stdout 就是 JSON-RPC 通道**：服务端任何 `print()` / Rich 输出都会污染协议，
  表现为客户端 `MCPError: Connection closed` 或解析失败。服务端日志只能走 `logging`（默认 stderr）。
- 多服务合成时 `MCPConfigTransport` 给工具名加 `{server}_` 前缀（`rag_kb_search`），单服务时不加。
  提示词与文档不要硬编码工具名，改用「清单见 `/mcp`」这种指向。

## 知识库（RAG）

- 百炼「知识检索服务」的 HTTP 接口**没有 `top_k`**：TopK、相似度阈值、rerank、最大召回数量都在
  控制台的检索服务里配。想在本地限制条数，只能拿到响应后截断 `nodes`。
- `nodes[].metadata` 的字段随知识库类型变化：`doc_id / doc_name / title / hier_title / content` 相对稳定，
  `doc_url`、`page_number` 等可能缺失，`_` 前缀（`_id`、`_knowledge_type`）是内部字段。
  解析时只用 dict 的 `get`，不声明必填，也不把 `_` 字段引用给用户。
- 错误不一定靠 HTTP 状态码：`success=false` / `status="ERROR"` 也可能带 200。必须显式检查 `success`，
  并以 `code`（`InvalidApiKey`、`THROTTLING.pipelineQPSLimit`…）做分支。
- 标准版知识库限流 **每 10 秒 10 次**（`429`）；模型一次回答可能连发多次 `kb_search`。
  `rag/search.py` 按 `Retry-After` 退避重试一次（封顶 2s），仍失败才报限流文案。
- 知识库只在**华北2（北京）与新加坡**可用；endpoint 以 `{workspaceId}` 为子域，换地域要改
  `RAG_BASE_URL_TEMPLATE`。
- 接口要求传 `images` 时不能是空数组；纯文本检索**不要**带这个字段。

## 知识库（百炼 OpenAPI / `gaca kb`）

- 写侧接口用 SDK `alibabacloud-bailian20231229`，**不要手写 HTTP**：同一个字段在不同接口上大小写不一致，
  `get_index_job_status` 序列化成 `pageSize`，`list_indices` 却是 `PageSize`。手写请求体必错其一。
- 字段类型也不统一：`AddFileResponseBody.success` 是**字符串** `"true"`/`"false"`，其余响应是 `bool`。
  判定失败要两种都兼容，只写 `success is False` 会漏掉 `"false"`。
- `list_indices` 的 `page_number` / `page_size` 在生成模型里是 `str`，传 int 会被 SDK 报类型错。
- `create_index` 的 `document_ids` 为空时**不发该字段**（传 `None`），发空数组服务端不接受。
- `apply_file_upload_lease` 的 `size_in_bytes` 是字符串，`md_5` 是 32 位小写 MD5，不是 SHA。
- 上传是两段式：先申请租约，再按租约返回的 `param.{url, method, headers}` **原样** PUT 字节，
  最后 `add_file` 登记。PUT 地址是 OSS 预签名链接，不要额外拼签名参数。
- `describe_file(workspace_id, file_id)` 与其余接口不同，**没有请求对象**，直接传 file_id。
- `delete_index` 的响应**没有 `data`**，只校验 `code` / `success`，不要按其余接口那样取 `data.id`。
- 管理接口走 AccessKey 签名（`bailian.cn-beijing.aliyuncs.com`），检索走 Bearer API Key，两套凭证互不用；
  管理客户端**不受** `rag_enabled` 控制，开关关着也能用 `gaca kb`。

## 命令执行

- **执行后端与权限规则不能共存于工作区内路径**：default 后端实现 `SandboxBackendProtocol` 后，
  `FilesystemMiddleware._set_permissions()` 的 `_all_paths_scoped_to_routes()` 要求每条权限路径都以
  `CompositeBackend` 的路由前缀开头，否则抛 `NotImplementedError`。`/sessions.db` 这类落回工作区的规则
  必然触发，因此 `build_agent()` 在这种组合下直接启动失败。`/global-memory/SOUL.md` 在路由前缀内，安全。
- `execute` 在 deepagents 0.7.46 是**从工具列表里过滤掉**，不是调用时返回错误。判断是否启用执行
  看 `backend.supports_execution()`（本项目经 `CommandExecBackend` 双继承 `FilesystemBackend` +
  `SandboxBackendProtocol` 拿到），别指望模型能看到"执行不可用"的提示。
- HITL 中断**不会**出现在 `stream_mode=["messages", "tools"]` 的事件流里。只能等流结束后读
  `await agent.aget_state(config)` 的 `.interrupts`，再用 `Command(resume={"decisions": [...]})` 续跑。
  拒绝同样走 `resume`（HITL 会补一条失败的 `ToolMessage`），否则历史里留下无结果的工具调用，下次请求 400。
- `interrupt_on` 的 `when` 在**中断与恢复时各调一次**，结果必须一致，否则 `ValueError`；
  判定函数必须是纯函数。`description` 回调的签名是 `(tool_call, state, runtime)` 三个位置参数。
- Windows 上 `C:\Windows\System32\bash.exe` 会静默把命令送进 WSL，Git Bash 的 `bash.exe` 又把 `D:` 显示成 `/d/`。
  `host` 执行器只能用 `cmd`（`shell=True`）或 `/bin/sh -c`，靠 `cwd=` 指定目录，不要裸调 `bash`。
- 命令体走 base64 + `encoding="utf-8", errors="replace"`；`stdin=DEVNULL`（没有 PTY）。
  脚手架会因此进交互菜单卡到超时，系统提示里必须给非交互写法（`-- --template vue`、`--yes`）。
- 超时转 `exit_code=124`；输出超过上限要截断并提示改用落盘日志 + `read_file`。
- Windows 上 `proc.kill()` 只结束 `cmd.exe`，它拉起的 `node.exe` / `timeout.exe` 会残留。
  必须 `Popen(creationflags=CREATE_NEW_PROCESS_GROUP)` 后用 `taskkill /F /T /PID <pid>` 杀整棵树；
  POSIX 对应 `start_new_session=True` + `os.killpg(os.getpgid(pid), SIGKILL)`。
- `langgraph.config.get_stream_writer()` 只在 `stream_mode` 含 `"custom"` 且处于图上下文时可用：
  未开 `custom` 时返回空操作 writer，不在图内（如单测直接调 `execute`）会抛异常。取值必须 try 兜底，
  推送也要 try/except，流坏了不能影响命令本身。
- `aexecute` 走 `asyncio.to_thread`，contextvars 会随之复制，所以 `execute()` 里取的 writer 在工具线程中仍有效。

## 编码

- 全仓库 UTF-8，无 BOM。
- Rich 在旧版 Windows 控制台按 GBK 编码输出，提示符/装饰字符只用 ASCII（如 `>`），否则 `UnicodeEncodeError`。
- rich 的 Markdown 渲染器把列表项目符号硬编码成 `•`（U+2022），不在 GBK 码表里，
  `console.print(Markdown(...))` 在旧控制台直接抛 `UnicodeEncodeError`。`cli/render.py` 的
  `print_markdown` 先探测编码，不支持时把渲染出的 Segment 里的项目符号降级成 `-`。
- 模型回答不能逐 token 直接打印（只会得到 `**粗体**`、表格源码），用 `render.MarkdownStream`
  按行缓冲：普通段落行凑齐换行就渲染，代码围栏、表格、列表与引用成组渲染（表格逐行渲染会
  退化成一条条带竖线的段落）。
- 思考内容走 `render.ReasoningStream` 按增量直接写灰色文本，不经 Markdown：思考常包含没写完的
  `**`、编号，逐块渲染只会闪烁。旧控制台按 GBK 输出，先过 `render.encodable_text`，
  否则模型吐 emoji 会抛 `UnicodeEncodeError` 打断整轮。
- 内置 `anthropic` 与自定义 anthropic 协议源默认不思考：要显示思考过程需设
  `GAI_THINKING_BUDGET_TOKENS`（最低按 1024 处理）；OpenAI 兼容的推理模型自己就会吐
  `reasoning_content`，无需配置。
- 向导的 API Key 走 `getpass`：管道或重定向输入时在 Windows 会阻塞，需在真实终端运行。
- `cli/terminal.read_key()` 假定调用方**已切 raw 模式**（POSIX 下行缓冲开着时方向键读不到）。
  凡是按键循环（`select()`、`prompt.read_line()`）都必须用 `with raw_mode():` 包住整个循环，
  不要只包单次读取。Windows 侧 `raw_mode()` 是空实现，`msvcrt` 逐键读取不需要预处理。

## 配置

- Windows 上 `os.chmod(0o600)` 只影响只读位，配置文件权限保护实际只在 POSIX 生效。
- `Settings` 未配置 `env_file`，仓库根的 `.env` **不会被读取**。
  不要依赖 `.env`；配置走 `GAI_*` 环境变量或 `~/.gaca/config.json` / `.gaca/config.json`。
- 项目级配置跟随**项目根**（`set_project_root()`），不是 `Path.cwd()`；`get_settings()` 有 `lru_cache`，
  改变项目根后必须 `cache_clear()`，否则仍读到上一个项目的配置。
- 长驻进程要**每次调用前**重读配置：`/rag`（`cli/repl.py`）与 MCP 服务端（`servers/rag.py`）都在
  执行前 `get_settings.cache_clear()` 再取新值，改完 `~/.gaca/config.json` 无需重启会话；
  只给其中一条通路加重读，两边就会看到不同状态。
- `gaca mcp list/get` 打印的是配置原文，输出前必须过 `cli/redact.py`（敏感键、`Authorization`
  头后半段、URL 查询串、`KEY=value` 参数）。新增展示字段时别绕过它，否则 token 直接落到终端
  与截图里。
- `debug` 不是日志级别开关：它经 `create_deep_agent(debug=)` 传给 `graph.compile(debug=)`，
  langgraph 据此把 `print_mode` 设成 `["updates", "values"]` 并直接 `print` 原始状态到 stdout。
  与 `logging` 无关，调它不会让 logger 变详细（`--trace` 是另一条渲染路径，也不读它）。
