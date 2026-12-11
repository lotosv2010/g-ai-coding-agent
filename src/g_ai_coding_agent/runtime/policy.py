"""危险命令启发式：决定 `execute` 前是否弹审批。

**这不是安全边界**，只是「让人看一眼」的过滤器；真正的边界是执行环境隔离与审批 UI
本身。命中时返回中文原因供菜单展示，未命中返回 `None`。

`interrupt_on` 的 `when` 谓词在中断与恢复时各调一次，结果必须一致，因此本模块只读
字符串、不访问状态，天然满足纯函数要求。
"""

from __future__ import annotations

import os
import re
import sys

__all__ = ["is_dangerous", "requires_approval"]

#: 危险模式 → 中文原因。顺序即优先级，命中第一条即返回。
_BLACKLIST: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), reason)
    for pattern, reason in (
        (r"\brm\s+-[a-zA-Z]*[rf]", "递归或强制删除"),
        (r"\bsudo\b", "提权执行"),
        (r"\b(chmod|chown|chattr|setfacl)\b", "修改文件权限或属主"),
        (r"\bdd\s+if=", "底层磁盘写入"),
        (r"\bmkfs(\.\w+)?\b", "格式化文件系统"),
        (r"\b(shutdown|reboot|halt|poweroff)\b", "关机或重启"),
        (r"\bkill\s+-9\b", "强制结束进程"),
        (r"\bgit\s+push\b", "推送到远端仓库"),
        (r"\bgit\s+reset\s+--hard\b", "丢弃本地改动"),
        (r"\bgit\s+clean\s+-[a-zA-Z]*[df]", "删除未跟踪文件"),
        (r"\b(curl|wget)\b[^|;]*\|\s*(sudo\s+)?(ba|z|k)?sh\b", "下载后直接执行脚本"),
        (r"\bdocker\b", "操作容器"),
        (
            r"\b(choco|winget|scoop|apt-get|apt|brew|yum|dnf|pacman)\s+(install|i|add)\b",
            "安装系统级软件包",
        ),
    )
)

#: 用于判断绝对路径的最小化切分：按 shell 控制符断开，避免把整串当一个命令。
_SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")

#: 绝对路径：POSIX `/x/y` 或 Windows `C:\x` / `C:/x`。
#: 前后排除 `:`（`https://`）、`=`（`--prefix=/usr`）与路径字符，减少误报。
_ABSOLUTE = re.compile(r"(?<![\w:/.\-=])(/[^\s'\"`;&|<>()]+|[A-Za-z]:[\\/][^\s'\"`;&|<>()]*)")

#: 允许的绝对路径：写入设备节点不构成越界写。
_ALLOWED = frozenset({"/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr", "/dev/tty"})


def is_dangerous(command: str, workdir: str) -> str | None:
    """命中的危险原因；未命中返回 `None`。`workdir` 是执行环境的真实工作目录。"""
    text = (command or "").strip()
    if not text:
        return None
    for pattern, reason in _BLACKLIST:
        if pattern.search(text):
            return reason
    return _outside_workspace(text, workdir)


def requires_approval(command: str, workdir: str, mode: str) -> str | None:
    """按审批策略决定是否需要人工确认：`always` 全弹、`never` 全放、其余按启发式。"""
    policy = (mode or "dangerous").strip().lower()
    if policy == "never":
        return None
    if policy == "always":
        return "审批策略为 always"
    return is_dangerous(command, workdir)


def _outside_workspace(command: str, workdir: str) -> str | None:
    """命令里出现不在 `workdir` 之下的绝对路径时返回原因（越界写）。"""
    root = os.path.normcase(os.path.normpath(os.path.abspath(workdir)))
    for segment in _SEGMENT_SPLIT.split(command):
        tokens = segment.split()
        previous = ""
        for index, token in enumerate(tokens):
            # 命令本身用绝对路径调用（`/usr/bin/python`、`C:\node\node.exe`）不算越界。
            if index == 0 and _looks_absolute(token):
                previous = token
                continue
            for match in _ABSOLUTE.finditer(token):
                raw = match.group(0)
                if raw in _ALLOWED:
                    continue
                # 输入重定向只读，不算越界写；输出重定向（`>` / `>>`）照常检查。
                if previous in {"<", "<<"} or previous.endswith("<"):
                    continue
                if not _inside(raw, root, workdir):
                    return f"路径不在工作区内：{raw}"
            previous = token
    return None


def _looks_absolute(token: str) -> bool:
    return token.startswith("/") or bool(re.match(r"^[A-Za-z]:[\\/]", token))


def _inside(raw: str, root: str, workdir: str) -> bool:
    target = os.path.normcase(os.path.normpath(_to_host_path(raw, workdir)))
    return target == root or target.startswith(root + os.sep)


def _to_host_path(raw: str, workdir: str) -> str:
    """把命令里的绝对路径转成宿主路径；Windows 上的 `/tmp/x` 视作当前盘根下的路径。"""
    if sys.platform == "win32" and raw.startswith("/"):
        drive = os.path.splitdrive(os.path.abspath(workdir))[0]
        return drive + os.sep + raw.lstrip("/\\")
    return os.path.abspath(raw)
