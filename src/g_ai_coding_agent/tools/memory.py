"""记忆笔记的磁盘 IO 与 `remember` 工具。

- 笔记按**本地日期**切分：`<memory_dir>/notes/YYYY-MM-DD.md`。
- 本模块只依赖标准库、pydantic 与 langchain-core，不 import `deepagents`；
  布局、预算与注入在 `agents/memory.py`，规格见 `docs/specs/008-memory.md`。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel, Field

__all__ = [
    "NOTES_DIR_NAME",
    "RememberInput",
    "append_note",
    "build_remember_tool",
    "note_filename",
    "note_path",
]

#: 笔记子目录名，与长期记忆文件同级。
NOTES_DIR_NAME = "notes"


def note_filename(day: date) -> str:
    """某天的笔记文件名，如 `2026-12-10.md`。"""
    return f"{day:%Y-%m-%d}.md"


def note_path(memory_dir: Path, day: date) -> Path:
    """某天笔记的宿主机路径。"""
    return memory_dir / NOTES_DIR_NAME / note_filename(day)


def append_note(
    memory_dir: Path,
    content: str,
    *,
    topic: str | None = None,
    now: datetime | None = None,
) -> Path:
    """把一条记录追加到当天笔记，返回写入的真实路径。

    文件不存在或为空时先写 `# YYYY-MM-DD 工作笔记` 标题；每条记录是
    `## HH:MM · topic` 小节 + 一个 `- ` 列表项。多行内容折进同一个 bullet。
    """
    moment = now or datetime.now()
    text = content.strip()
    if not text:
        raise ValueError("笔记内容为空")

    path = note_path(memory_dir, moment.date())
    path.parent.mkdir(parents=True, exist_ok=True)

    exists = path.exists()
    existing = path.read_text(encoding="utf-8") if exists else ""

    parts: list[str] = []
    if not existing.strip():
        parts.append(f"# {moment:%Y-%m-%d} 工作笔记\n")
    elif not existing.endswith("\n"):
        parts.append("\n")

    label = topic.strip() if topic and topic.strip() else ""
    heading = f"## {moment:%H:%M}" + (f" · {label}" if label else "")
    bullet = "- " + text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\n  ")
    parts.append(f"{heading}\n\n{bullet}\n")

    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(parts))
    return path


class RememberInput(BaseModel):
    """`remember` 工具入参。"""

    content: str = Field(
        min_length=1,
        max_length=2000,
        description="要记住的一条信息；不要包含密钥、令牌或密码。",
    )
    topic: str | None = Field(
        default=None,
        max_length=40,
        description="可选主题标签，如「用户偏好」。",
    )


def build_remember_tool(memory_dir: Path, *, virtual_dir: str = "/memory") -> BaseTool:
    """构造绑定到某个记忆目录的 `remember` 工具。

    模型没有时钟，时间戳只能由工具按真实本地时间打；用闭包固定目录，
    工具不读全局配置，也不会绕过 `memory_enabled`。
    """

    @tool("remember", args_schema=RememberInput)
    def remember(content: str, topic: str | None = None) -> str:
        """把一条值得跨会话记住的信息追加到今天的记忆笔记，返回写入的虚拟路径。"""
        path = append_note(memory_dir, content, topic=topic)
        return f"已写入 {virtual_dir}/{NOTES_DIR_NAME}/{path.name}"

    return remember
