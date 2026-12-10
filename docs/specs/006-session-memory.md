# 006 会话记忆与持久化

## 目标

把 REPL 从「裸模型单轮调用」升级为「多轮智能体会话」：历史由 LangGraph checkpointer 承担，
进程退出后能续接，`/new` 与 `/sessions` 管理多条会话。

## 决策记录

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 历史载体 | LangGraph `checkpointer` + `thread_id` | 图状态（消息、文件、子 agent 状态）整块持久化，天然支持中断续接与分叉 |
| 不用 `RunnableWithMessageHistory` | 弃用 | langchain-core 1.9 起标记弃用，2.0 移除；且只管消息，不管图状态 |
| 不用 `FileChatMessageHistory` | 弃用 | 位于 `langchain-community`（已 sunset），需额外引入整个包 |
| 会话键 | `str(uuid7())` | 官方建议；时间有序，`/sessions` 排序与调试都方便 |
| 后端存储 | `AsyncSqliteSaver`（`langgraph-checkpoint-sqlite`） | 单文件、零外部依赖，与 `GAI_SESSION_DB` 对齐 |
| Agent 工作区 | `CompositeBackend`：默认 `FilesystemBackend` 落工作区，`/memory/`、`/global-memory/` 路由到状态目录 | 系统状态在工作区之外，见 `007-workspace-filesystem.md` 与 `009-directory-layout.md` |
| 会话库位置 | `<state_dir>/sessions.db`（`~/.gaca/projects/<key>/`） | 不在智能体可写区，清理工作区不丢历史；工作区内的同名文件才需要 deny 兜底 |

## 装配层 API

`agents/assembly.py`：

```python
@dataclass(frozen=True, slots=True)
class AgentBundle:
    agent: CompiledStateGraph[Any, Any, Any, Any]
    model: BaseChatModel      # 预留：后续 middleware 需要拿到模型
    label: str                # "provider:model"，用于 banner 与会话元数据

def build_agent(
    name: str | None = None,          # 别名 / provider:model / None=默认
    *,
    checkpointer: BaseCheckpointSaver | None,
    settings: Settings | None = None,
    paths: RuntimePaths | None = None,  # 为空时按 cwd 推导，见 config/layout.py
    backend: BackendProtocol | None = None,
    store: BaseStore | None = None,
) -> AgentBundle: ...
```

- 模型复用 `llm.build_chat_model()`；`ProviderConfigError` 原样上抛（配置类错误与装配错误分开处理）。
- 其余异常包成 `AgentBuildError`，CLI 打印后退出，不打印堆栈。
- `backend=None` → `CompositeBackend(default=FilesystemBackend(paths.workspace_root), routes={"/memory/": …,
  "/global-memory/": …})`（`virtual_mode=True`）。`LocalShellBackend` 明确不用：任意命令，
  违反「不得写入工作区以外路径」。
  记忆与权限只在 `backend is None` 时叠加；显式传入的 backend 原样使用。
  P4 换沙盒时**不能只替换 `backend`**：沙盒后端支持执行，带执行能力的后端叠加默认 deny 权限会抛
  `NotImplementedError`；需改用 `CompositeBackend` 把受保护路径路由到非执行后端，或把权限规则限定在
  路由前缀内，签名可保持不变。详见 `docs/pitfalls.md`。
- `paths` 由 CLI 一次解析后传入；`/model` 重建 agent 时沿用同一份，避免状态目录漂移。
- `store=` 是跨会话记忆入口（`StoreBackend` / `CompositeBackend`），本轮固定传 `None`，见「边界」。

## 会话元数据表

checkpointer 自己的 `checkpoints` 表是私有 schema，不直接查；另建一张表用于「列出会话」，
也能覆盖「已建档但还没发过消息」的空会话。

```sql
CREATE TABLE IF NOT EXISTS gaca_sessions (
    thread_id  TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,             -- ISO-8601 UTC，秒精度
    updated_at TEXT NOT NULL,
    model      TEXT NOT NULL DEFAULT '',  -- 最近使用的 provider:model
    preview    TEXT NOT NULL DEFAULT ''   -- 首条用户输入，截断 80 字符
);
CREATE INDEX IF NOT EXISTS idx_gaca_sessions_updated ON gaca_sessions (updated_at DESC);
```

- 与 checkpointer 共用同一个 sqlite 文件（`GAI_SESSION_DB`，默认 `<state_dir>/sessions.db`，
  即 `~/.gaca/projects/<key>/sessions.db`）。
- `SessionStore` 用 `aiosqlite`，与 saver 在同一事件循环；**每次写都显式 `commit`**
  （aiosqlite 默认 legacy 事务模式，不提交表里查不到）。
- `preview` 只写第一次，保证列表里始终是「第一句话」；`model` 为空的更新不覆盖旧值。

## 数据库路径

`config/layout.py::resolve_session_db(raw, *, state_dir, project_root)`：

| 输入 | 结果 |
| --- | --- |
| 未设置 | `<state_dir>/sessions.db` |
| `:memory:` / `memory:` | `None` → 内存 checkpointer + 内存元数据表 |
| 相对路径 | 按**项目根**解析（`--workspace` 时即该目录），不随进程 cwd 漂移 |
| 绝对路径 | 原样；父目录自动创建 |

传给 `AsyncSqliteSaver.from_conn_string` 的是普通路径字符串，不拼 `file:` URI（Windows 反斜杠会坏）。
`state_dir` 可用 `GAI_STATE_DIR` 覆盖，缺省 `~/.gaca/projects/<项目 key>/`。

## 生命周期

```python
async with open_checkpointer(paths.session_db) as ckpt, SessionStore.open(paths.session_db) as store:
    bundle = build_agent(model_name, checkpointer=ckpt.saver, paths=paths)
```

- 全 REPL 只开一个 saver，`/model` 重建 agent 时复用同一连接（新建 saver 会泄漏连接、Windows 退出挂起）。
- `AsyncSqliteSaver.from_conn_string` 是 `@asynccontextmanager`，**没有 `aclose()`**；
  退出由 `AsyncExitStack` 关闭上下文完成。`setup()` 幂等。
- 打开失败（缺依赖 / 磁盘只读 / sqlite 损坏）降级到 `InMemorySaver`，banner 提示「会话不会跨进程保存」，
  不阻断会话。
- 每轮 `durability="sync"`：每步落盘，进程被杀也能续接，代价是略慢。

## 续接判定

启动（非 `--new`）时：

1. `store.latest()` 取 `updated_at` 最新的会话；无则新建。
2. **以 `saver.aget_tuple({"configurable": {"thread_id": tid}})` 为准**确认该 thread 真有检查点；
   元数据残留但 checkpointer 里查不到时按新会话处理。
3. `aget_state()` 看 `next`：非空说明上次进程在生成中途被杀，先续接（见下）；
   为空则打印「已恢复会话」一行摘要后进入循环。

## 中断续接

`state.next` 非空时**不注入新输入**，直接 `astream(None, config)` 把挂起的节点跑完。

不要改为分叉到 `parent_config`：若中断发生在「模型已产出工具调用、工具尚未执行」，回退会让历史里
留下没有结果的工具调用，OpenAI / Anthropic 都会直接返回 400。

只有续接本身失败时，才回退到 `parent_config` 的检查点（本轮完全没检查点时弃用该 thread）。

## 流式过滤

`stream_mode=["messages", "tools"]` 的多模式产出 `(mode, payload)`。`messages` 流里同时有：

- 主图模型节点的 token（要打印）
- `tools` 节点与子 agent 的 `ToolMessage`（最终结果，不是 token）
- 中间件节点、嵌套图（子 agent）的模型输出
- 节点收尾时整条消息的重放（与 token 重复）

三重过滤，缺一不可：

```python
isinstance(chunk, AIMessageChunk)
and meta.get("langgraph_node") == "model"
and "|" not in str(meta.get("langgraph_checkpoint_ns") or "")
```

- `content == ""` 的收尾 chunk 必须跳过，否则每轮多一个换行。
- 按 `chunk.id` 分段补换行，让「说一句 → 调工具 → 再说」排版正确。
- 打印用 `console.print(text, end="", markup=False, highlight=False, soft_wrap=True)`：
  `markup=False` 必须保留（模型输出常含 `[`）。
- `SummarizationMiddleware` 的总结调用带 `TAG_NOSTREAM`，不会混进 messages 流。

## 工具事件

`tools` 流的 payload 是 dict：

| `event` | 字段 | 处理 |
| --- | --- | --- |
| `tool-started` | `tool_call_id` / `tool_name` / `input` | 打印一行 `* <name>  <关键入参>` |
| `tool-output-delta` | `tool_call_id` / `delta` | 不打印（太吵） |
| `tool-finished` | `tool_call_id` / `output` | 不打印 |
| `tool-error` | `tool_call_id` / `message` | 走 stderr，黄色 |

`tool-error` 不带 `tool_name`，按 `tool_call_id` 关联 `tool-started` 记下的名字。
默认 `subgraphs=False` 已按命名空间过滤，子 agent 的工具事件不会冒到主图。

## 失败回退

checkpointer 模式下**可以**回退，语义是「分叉」而非「删除」：

1. 每轮开始前记 `pre_turn_id = state.config.configurable.checkpoint_id`（空会话为 `None`）。
2. 失败（配置错误 / 网络 / `KeyboardInterrupt`）不终止会话，记 `pending_redo = pre_turn_id or "empty"`。
3. 下一条输入前：
   - `"empty"`（首轮就失败，没有可回退的检查点）→ `saver.adelete_thread(thread_id)`；
   - 有 id → `config={"configurable": {"thread_id": ..., "checkpoint_id": pre_turn_id}}`。
4. 分叉产生的检查点会成为该 thread 的新 head，失败那轮的消息不进入后续上下文。

**不要**用 `aupdate_state(RemoveMessage(...))` 做回滚：目标检查点没有该消息 id 时抛
`ValueError: Attempting to delete a message with an ID that doesn't exist`（已实测）。

不分叉、直接从 head 续发，会把两条 `HumanMessage` 一起送进模型。

## 命令

| 命令 | 行为 |
| --- | --- |
| `/model` | 列出别名与当前模型 |
| `/model <名称>` | 重建 agent，**复用同一 saver，`thread_id` 不变** → 历史保留 |
| `/new` | 新 `uuid7` thread id，`touch` 建档，模型沿用当前 bundle |
| `/sessions` | 按 `updated_at` 倒序列出，`cli/select.py` 选择；只改 `thread_id`，不重建 agent |
| `/help` | 帮助 |
| `/exit`、`/quit` | 退出 |

`gaca --new`：跳过续接，直接开新会话。

## 依赖

```toml
"langgraph-checkpoint>=4.3.1,<5"
"langgraph-checkpoint-sqlite>=3.1.3,<4"
"aiosqlite>=0.20,<0.22"
```

- 必须 `langgraph-checkpoint` 4.3.x：`DeepAgentState.messages` 用
  `DeltaChannel(..., snapshot_frequency=50)`，配套的 `DeltaChannelHistory` 在 4.3.2 才有。
- `langgraph-checkpoint-sqlite` 3.1.3 会带入 `sqlite-vec`，但 `checkpoint/sqlite/aio.py` 不 import 它；
  装不上时按降级处理，不阻塞。
- 降级阶梯：① 正常 `uv sync`；② 无 wheel 的平台 `uv pip install --no-deps` 并在此记录偏差；
  ③ 运行期打不开 → `InMemorySaver` + banner 提示；④ `GAI_SESSION_DB=:memory:` 调试。

## 边界

- 不写工作区以外路径：智能体文件操作经 `CompositeBackend` 落在工作区、`/memory/`、`/global-memory/`；
  会话库与记忆本身在 `~/.gaca` 下，不在智能体可写区。仅当 `GAI_SESSION_DB` 被指回工作区时，
  `_protect_session_db()` 才为该精确文件名补 deny（`-wal` / `-shm` / `-journal` 逐个列，不用通配符）。
- 无跨会话知识共享：`store=` 未接入，`/sessions` 之间不共享；跨会话的沉淀走文件记忆（见 008）。
- 不调压缩参数：沿用 deepagents 自带 `SummarizationMiddleware` 默认值。
- 无 LangSmith 托管：checkpointer / store 全部本地管理。
- `execute` 工具在本轮不可用（无沙盒），系统提示已明确告知模型不要反复重试。

## 验收标准

1. 同一会话内多轮问答能记住上文。
2. `/exit` 后重开 `gaca` 自动续接，同一问题仍记得（跨进程持久化）。
3. `/new` 后新会话不记得，`/sessions` 能选回旧会话。
4. `/model` 切换后历史保留。
5. 请求失败后会话存活，且失败那轮不进入后续上下文。
6. 流式输出不重复、不吞字，工具调用提示只出现一次。
7. 会话库落在 `~/.gaca/projects/<key>/` 或 `GAI_STATE_DIR`，`workspace/` 下不出现 `sessions.db`；
   清理工作区后重开 `gaca` 仍能 `/sessions` 列出历史。

## 相关文件

```
agents/{assembly,sessions,memory,__init__}.py
cli/{main,repl,commands,render,select,migrate}.py
config/{layout,settings,paths}.py   # workspace_root / state_dir / session_db
```
