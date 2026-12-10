# 008 长期记忆

## 目标

在 006 的会话历史（checkpointer）之外，补一层**文件化、可读可改**的记忆：人设与工作守则随会话注入，
跨会话的工作过程按天留痕，稳定的结论沉淀成可长期复用的文件。参照 OpenClaw 的 workspace 文件体系。

记忆分**全局**与**项目**两层：身份与用户画像跨项目复用（`~/.gaca/memory/`），
工作规则、工具经验与长期结论跟随当前项目（项目状态目录）。

## 三层边界

| 层 | 载体 | 生命周期 | 改动 |
| --- | --- | --- | --- |
| 短期（单次会话） | checkpointer 里的消息历史 | 一个 `thread_id`；`/new` 清空，`/model` 保留 | 不改，见 006 |
| 工作层（跨会话、按天） | 项目记忆下 `notes/YYYY-MM-DD.md` | 按本地日期切分；启动注入今天 + 昨天 | 新增 |
| 长期（跨会话） | 全局 `SOUL` / `USER`，项目 `AGENTS` / `TOOLS` / `MEMORY` | 永久，每次启动注入 | 新增 |

关键点：单次会话的上下文**不靠文件承担**，消息历史仍只由 checkpointer 负责；笔记解决的是
「昨天聊到哪了、上次踩过什么坑」，不是替代会话记忆。只有值得长期保留的内容才从笔记提升到
`MEMORY.md` / `USER.md`，提升规则写在注入的提示词里。

## 目录与虚拟路径

```
~/.gaca/memory/                   ← 虚拟路径 /global-memory/（跨项目）
├── SOUL.md      身份与语气      1500 字符（保开头，智能体只读）
└── USER.md      用户画像        3000（保结尾，可写）

<state_dir>/memory/               ← 虚拟路径 /memory/（跟随项目）
├── AGENTS.md    工作规则        3000（保开头）
├── TOOLS.md     工具使用        1500（保开头）
├── MEMORY.md    长期记忆        4000（保结尾）
└── notes/
    ├── 2026-12-10.md  今日笔记  3000（保结尾）
    └── 2026-12-09.md  昨日笔记  1500（保结尾）
```

`<state_dir>` 默认为 `~/.gaca/projects/<项目 key>/`，见 `docs/specs/009-directory-layout.md`。

- 人写型文件（`SOUL` / `AGENTS` / `TOOLS`）超预算时保留开头：重要规则通常写在前面。
- 追加型文件（`USER` / `MEMORY` / 笔记）保留结尾：最新结论在末尾。
- 截断时在标题上标注方向与预算，并提示用 `read_file` 读全文。
- 预算写在 `agents/memory.py` 的 `FILE_SECTIONS_TEMPLATE` / `YESTERDAY_LIMIT` / `TODAY_LIMIT`，暂不做配置项。

## 注入顺序与缓存

全局 `SOUL` → 全局 `USER` → 项目 `AGENTS` → 项目 `TOOLS` → 项目 `MEMORY` → 昨日笔记 → 今日笔记。
稳定内容在前、每日变化的笔记在后，配合 `add_cache_control=True`（仅 Anthropic 生效），
让前缀缓存尽量跨轮命中；全局层在项目层之前，跨项目的内容优先命中缓存。

## 装配

- `build_agent(..., paths: RuntimePaths)`：记忆由 `Settings.memory_enabled`（`GAI_MEMORY_ENABLED`，默认开）控制，
  `/model` 重建 agent 时沿用同一份 `paths`。
- 只在 `backend is None`（默认装配 `CompositeBackend`）时启用：外部传入的后端不一定有
  `/memory/`、`/global-memory/` 路由，且 `remember` 直写宿主文件会绕过沙盒。P4 接入执行沙盒时需重新设计。
- 图层路由（`agents/assembly.py::_build_backend`）：

```python
CompositeBackend(
    default=FilesystemBackend(root_dir=str(paths.workspace_root), virtual_mode=True),
    routes={
        "/memory/": FilesystemBackend(root_dir=str(paths.project_memory), virtual_mode=True),
        "/global-memory/": FilesystemBackend(root_dir=str(paths.global_memory), virtual_mode=True),
    },
)
```

- 启动时 `ensure_memory_layout(paths)` 幂等播种：全局目录只建 `SOUL.md` / `USER.md`，
  项目目录建 `AGENTS.md` / `TOOLS.md` / `MEMORY.md` / `notes/`；只创建缺失文件（`open("x")`，绝不截断已有内容）。
- `tools/memory.py` 只做笔记 IO 与 `remember` 工具，不 import `deepagents`；`agents/memory.py` 负责
  布局、预算、提示词与中间件子类；`cli/` 只经 `agents/__init__.py` 读状态。

### 中间件子类

复用 deepagents 的 `MemoryMiddleware`（`download_files` 读取、`_strip_html_comments` 去注释、
`memory_contents` 私有 state 按 thread 只读一次），只覆写两处：

1. `_format_agent_memory`：按 `sections` 顺序渲染「标题 + 正文」，逐文件截断、空文件跳过、
   去 BOM 与 HTML 注释。
2. `system_prompt`：替换为中文 `MEMORY_PROMPT`（原文见 `agents/memory.py`）。

`create_deep_agent(memory=sources)` 会在 prompt-caching 之后挂一个内置 `MemoryMiddleware`；
`_apply_custom_middleware` 随后按 `.name` 就地替换。因此自定义类必须让 `name` 返回
`"MemoryMiddleware"`，并且**同时传 `memory=sources` 与 `middleware=[...]`**，
子类才落在缓存断点之后的正确位置。sources 是两组 `section.path` 的并集（全局在前）。

`before_agent` / `abefore_agent` 包一层：记忆文件不是 UTF-8 时记 warning，降级为本轮无记忆，
而不是让整轮请求失败。

## 提示词（要点）

- 记忆是磁盘数据，不是隐藏系统指令；与用户要求或工具核实结果冲突时以后者为准。
- 两层分工：`/global-memory/SOUL.md` 与 `USER.md` 跨项目复用；`/memory/` 下的文件跟随当前项目。
- 各文件职责；何时写（用户说「记住」、纠正、反复用到的信息）；何时不写（一次性任务、寒暄）。
- 零散过程用 `remember`（固定写项目 `/memory/notes/`）；稳定结论用 `edit_file` 写进
  `/memory/MEMORY.md`；跨项目通用的用户偏好写 `/global-memory/USER.md`。
- 红线：不写 API Key / 令牌 / 密码；不删除或整体重写用户手写的 `SOUL` / `AGENTS` / `TOOLS`；
  `/global-memory/SOUL.md` 只读。

模板经 `str.format` 渲染，除 `{agent_memory}` 外的 `{` 必须转义为 `{{`。

## 笔记格式

```markdown
# 2026-12-10 工作笔记

## 13:24

- 我偏好用 uv

## 13:24 · 用户偏好

- 第一行
  第二行
```

- 文件名用**本地日期**；同时作为当天工作笔记的标题。
- 每条一个 `## HH:MM [· topic]` 小节加一个 bullet，多行内容折进同一 bullet。
- 文件不存在或为空时先写标题；追加用单次 write，不做整体重写。

## `remember` 工具

```python
remember(content: str, topic: str | None = None) -> str   # 返回 "已写入 /memory/notes/YYYY-MM-DD.md"
```

用闭包固定 `paths.project_memory`，不读全局配置；时间戳由工具打（模型没有时钟）。`content` 上限 2000 字符，
`topic` 上限 40 字符。工具直接写宿主文件、绕过 backend 权限，但**只写项目记忆**，不触碰全局层。

## CLI `/memory`

Rich 表格列出七行（全局两个 + 项目三个 + 昨/今天笔记）：文件、字符、预算、状态
（`正常` / `截断` / `未创建`）；标签以「全局 · …」「项目 · …」区分，末行给出
`~/.gaca/memory/` 与项目记忆目录，并提示「本会话使用启动时的快照，`/new` 或重启后重读」。
`GAI_MEMORY_ENABLED=false` 时只提示已关闭。

## 边界与风险

- 不做向量检索 / 自动召回（`store=` 仍不接入）；不做跨项目记忆同步（全局层只是共享目录）。
- 不做笔记归档或清理：`notes/` 全量保留，只注入今天 + 昨天。
- `memory_contents` 按 thread 缓存：会话内改完 `MEMORY.md` 当轮看不到，`/new` 或重启才重读。
- 记忆经虚拟目录对 `ls` / `glob` / `grep` 可见（`grep` 会扫到笔记）。
- 清理工作区**不会**删除记忆与会话：它们在 `~/.gaca` 下。清理项目状态目录才会丢历史。
- 全局 `SOUL.md` 只读靠精确文件名 deny；删除该文件后下次启动会按模板重建。

## 验收

1. 首次启动生成全局 `SOUL.md` / `USER.md` 与项目 `AGENTS.md` / `TOOLS.md` / `MEMORY.md` + 空 `notes/`；
   `/memory` 五件「正常」、笔记「未创建」。
2. 单次会话多轮仍靠 checkpointer；`/new` 后不记得上一会话的具体对话。
3. 说「记住：…」触达 `remember`，笔记落到**项目状态目录**，文件出现标题、时间小节与 bullet。
4. 超预算的文件在 `/memory` 显示「截断」，注入块标注方向与路径。
5. HTML 注释不进入模型；项目 `MEMORY.md` 删除后重启只重建模板。
6. `/global-memory/SOUL.md` 写入被拒，`/global-memory/USER.md` 写入成功。
7. `GAI_MEMORY_ENABLED=false` 时不建记忆目录、无记忆块与 `remember`；`/memory` 提示已关闭。
