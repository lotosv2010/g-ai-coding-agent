"""子 Agent：三层定义目录接入 deepagents 的声明式 `SubAgent`。

| 目录 | 谁能改 |
| --- | --- |
| 包内 `subagents/` | 随版本发布，只读 |
| `~/.gaca/agents/<name>.md` | 用户自己写，跨项目复用 |
| `<项目根>/.gaca/agents/<name>.md` | 跟随仓库 |

加载顺序即优先级：按「内置 → 用户 → 项目」扫描，同名后者覆盖前者。
内置的那几个走通用约定（不写死某个仓库的分层规则）；项目专属规则放项目层覆盖。
frontmatter 只有 `name` / `description` / 可选 `tools`，Markdown 正文就是子 Agent 的
`system_prompt`。

deepagents 在构图时静态编译 `subagents`，所以定义改动要重启或 `/model` 重建才生效，
没有热重载。

两个容易踩的语义：

- `tools` **完全替换**子 Agent 的非内置工具表；不写这个键才继承父的全部工具。
  文件系统工具来自 `FilesystemMiddleware`，与 `tools` 是两条独立通道——只声明
  `remember` 之类的非内置工具时，文件工具仍是全量。
- 要收窄文件工具，就把文件工具名写进 `tools`，本模块据此替换子 Agent 的
  `FilesystemMiddleware`。`read_file` 是框架硬性要求，缺了构造时抛 `ValueError`，
  所以自动补齐。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any, cast, get_args

import yaml
from deepagents import SubAgent
from deepagents.backends.protocol import BackendProtocol
from deepagents.middleware.filesystem import FilesystemMiddleware, FsToolName
from langchain_core.tools import BaseTool

from g_ai_coding_agent.config import RuntimePaths

__all__ = [
    "AGENTS_SOURCE_LABELS",
    "GENERAL_PURPOSE_NAME",
    "SubAgentEntry",
    "builtin_subagents_dir",
    "load_subagent_specs",
]

#: 定义文件后缀：一个目录下一个 `<name>.md`。
AGENT_FILE_SUFFIX = ".md"

#: 包内子 Agent 目录名（与 `prompts/`、`skills/` 同级；纯数据目录，不是 Python 包）。
BUILTIN_SUBAGENTS_DIR_NAME = "subagents"

#: 名称规则与技能一致：1–64 字符、小写字母 / 数字 / 连字符。
_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

#: deepagents 自动注入的子 Agent 名；重名会抑制默认 GP，必须保留。
GENERAL_PURPOSE_NAME = "general-purpose"

#: 文件系统工具名，直接从 deepagents 的 `FsToolName` 推导，避免手抄漂移。
FS_TOOL_NAMES: frozenset[str] = frozenset(get_args(FsToolName))

#: `FilesystemMiddleware` 强制要求的工具，缺失会直接抛 `ValueError`。
_REQUIRED_FS_TOOL = "read_file"

#: `/agents` 的展示标签。
AGENTS_SOURCE_LABELS: dict[str, str] = {
    "builtin": "内置",
    "user": "用户",
    "project": "项目",
}


def builtin_subagents_dir() -> Path:
    """包内子 Agent 目录的宿主路径。

    与 `skills.builtin_skills_dir()` 同理：用 `importlib.resources` 定位而不是拼
    `__file__`；zip 安装下拿不到真实目录时，扫描结果为空并只留一条「目录不存在」以外的
    自然结果——内置定义缺失不该阻止会话启动。
    """
    return Path(str(files("g_ai_coding_agent").joinpath(BUILTIN_SUBAGENTS_DIR_NAME)))


@dataclass(frozen=True, slots=True)
class SubAgentEntry:
    """`/agents` 的一行；`tools` 为 `None` 表示未声明（继承父工具）。"""

    name: str
    description: str
    #: `user` 或 `project`。
    source: str
    path: Path
    system_prompt: str
    tools: tuple[str, ...] | None = None

    @property
    def label(self) -> str:
        return AGENTS_SOURCE_LABELS.get(self.source, self.source)


def load_subagent_specs(
    paths: RuntimePaths,
    *,
    tools: Sequence[BaseTool],
    backend: BackendProtocol,
) -> tuple[list[SubAgent], tuple[SubAgentEntry, ...], tuple[str, ...]]:
    """读取两层目录，返回（子 Agent spec、展示条目、告警）。

    一切问题都进告警并跳过该文件，不抛异常：一个写坏的 `.md` 不该让整个会话起不来。
    """
    entries: dict[str, SubAgentEntry] = {}
    warnings: list[str] = []
    for source, directory in (
        ("builtin", builtin_subagents_dir()),
        ("user", paths.user_agents),
        ("project", paths.project_agents),
    ):
        for entry in _scan(directory, source, warnings):
            # dict 赋值即覆盖；先扫用户层、后扫项目层，同名项目赢。
            entries[entry.name] = entry

    tools_by_name = {tool.name: tool for tool in tools}
    specs: list[SubAgent] = []
    loaded: list[SubAgentEntry] = []
    for entry in entries.values():
        specs.append(_build_spec(entry, tools_by_name, backend, warnings))
        loaded.append(entry)
    return specs, tuple(loaded), tuple(warnings)


def _scan(directory: Path, source: str, warnings: list[str]) -> list[SubAgentEntry]:
    """扫描一个来源目录；目录不存在视为没有定义，不记告警。"""
    if not directory.is_dir():
        return []
    entries: list[SubAgentEntry] = []
    for path in sorted(directory.glob(f"*{AGENT_FILE_SUFFIX}")):
        if not path.is_file():
            continue
        entry = _read_entry(path, source, warnings)
        if entry is not None:
            entries.append(entry)
    return entries


def _read_entry(path: Path, source: str, warnings: list[str]) -> SubAgentEntry | None:
    """读一个定义文件；任何不合规都记一条告警并返回 None。"""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        warnings.append(f"{path}: 读取失败（{_one_line(exc)}）；已跳过")
        return None

    meta, body, error = _parse_frontmatter(text)
    if error is not None:
        warnings.append(f"{path}: {error}；已跳过")
        return None
    assert meta is not None  # error 为 None 时 meta 必为 dict

    raw_name = meta.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        warnings.append(f"{path}: 缺少 name；已跳过")
        return None
    name = raw_name.strip()
    if not _NAME_PATTERN.fullmatch(name):
        warnings.append(f"{path}: name 只能是小写字母 / 数字 / 连字符（1–64 字符）；已跳过")
        return None
    if name != path.stem:
        warnings.append(f"{path}: name（{name}）必须与文件名（{path.stem}）一致；已跳过")
        return None
    if name == GENERAL_PURPOSE_NAME:
        warnings.append(f"{path}: {GENERAL_PURPOSE_NAME} 是 deepagents 保留名；已跳过")
        return None

    raw_description = meta.get("description")
    if not isinstance(raw_description, str) or not raw_description.strip():
        warnings.append(f"{path}: 缺少 description；已跳过")
        return None
    if not body:
        warnings.append(f"{path}: 正文为空，子 Agent 没有 system_prompt")

    tools = _parse_tools(meta, path, warnings)
    return SubAgentEntry(
        name=name,
        description=raw_description.strip(),
        source=source,
        path=path,
        system_prompt=body,
        tools=tools,
    )


def _parse_frontmatter(text: str) -> tuple[dict[str, Any] | None, str, str | None]:
    """拆 `---` 包裹的 frontmatter；返回（元数据、正文、错误）。

    与前缀是否恰好出现在首行无关的宽松写法不采用：定义文件统一要求首行 `---`。
    """
    normalized = text.replace("\r\n", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, "", "缺少以 `---` 开头的 frontmatter"
    try:
        end = lines.index("---", 1)
    except ValueError:
        return None, "", "frontmatter 没有结束的 `---`"
    raw = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1 :]).strip()
    try:
        parsed = yaml.safe_load(raw) if raw.strip() else {}
    except yaml.YAMLError as exc:
        return None, "", f"frontmatter YAML 非法（{_one_line(exc)}）"
    if parsed is None:
        parsed = {}
    if not isinstance(parsed, dict):
        return None, "", "frontmatter 不是键值映射"
    return parsed, body, None


def _parse_tools(
    meta: Mapping[str, Any], path: Path, warnings: list[str]
) -> tuple[str, ...] | None:
    """解析 `tools`：逗号串或列表；返回 None 表示未声明（继承父工具）。

    `all` / `*` / 空值都归一化为「未声明」——与 `FilesystemMiddleware(tools="all")`
    的心智一致。列表里出现未知项由构造 spec 时告警丢弃。
    """
    if "tools" not in meta:
        return None
    raw = meta["tools"]
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text or text.lower() in {"all", "*"}:
            return None
        names = [part.strip() for part in text.split(",")]
    elif isinstance(raw, list):
        names = []
        for item in raw:
            if not isinstance(item, str):
                warnings.append(f"{path}: tools 列表里有非字符串项 {item!r}，已忽略")
                continue
            names.append(item.strip())
        if any(name.lower() in {"all", "*"} for name in names):
            return None
    else:
        warnings.append(f"{path}: tools 必须是逗号分隔字符串或列表，已按未声明处理")
        return None
    return tuple(name for name in names if name)


def _build_spec(
    entry: SubAgentEntry,
    tools_by_name: Mapping[str, BaseTool],
    backend: BackendProtocol,
    warnings: list[str],
) -> SubAgent:
    """把一条定义转成声明式 `SubAgent`。

    - 未声明 `tools`：`tools` 与 `middleware` 两个键**都不出现**，子 Agent 才继承父工具；
    - 声明了：文件工具名交给替换用的 `FilesystemMiddleware`，其余按名映射成工具实例。
      替换件不传 `permissions`——父中间件若有权限规则，框架会自己 `_with_permissions`
      复制过来；传一份不同的非空规则会直接抛 `ValueError`。
    """
    spec: SubAgent = {
        "name": entry.name,
        "description": entry.description,
        "system_prompt": entry.system_prompt,
    }
    if entry.tools is None:
        return spec

    fs_names = [name for name in entry.tools if name in FS_TOOL_NAMES]
    selected: list[BaseTool] = []
    for name in entry.tools:
        if name in FS_TOOL_NAMES:
            continue
        tool = tools_by_name.get(name)
        if tool is None:
            warnings.append(f"{entry.path}: 未知工具 `{name}`（不在当前工具表里），已忽略")
            continue
        selected.append(tool)

    # 空列表是合法声明：非内置工具清空，文件工具保持全量（来自父中间件）。
    spec["tools"] = selected
    if fs_names:
        if _REQUIRED_FS_TOOL not in fs_names:
            fs_names.append(_REQUIRED_FS_TOOL)
        # 去重保序；元素已在 FS_TOOL_NAMES 里筛过。
        fs_tools = [cast("FsToolName", name) for name in dict.fromkeys(fs_names)]
        # 声明式 spec 的 `middleware` 只收裸 `AgentMiddleware` 列表，具体泛型参数由框架在
        # `_apply_custom_middleware` 里按名替换时消化。
        middleware_spec: list[Any] = [
            FilesystemMiddleware(backend=backend, tools=fs_tools)
        ]
        spec["middleware"] = middleware_spec
    return spec


def _one_line(exc: BaseException | str) -> str:
    """把多行异常压成一行，告警列表里能看。"""
    text = str(exc).strip().splitlines()
    return text[0] if text else exc.__class__.__name__
