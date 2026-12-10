"""`--trace` 逐步渲染：模型步骤、工具调用与结果。

过程信息（步骤、推理、工具调用与结果）统一灰色，行首带 `AGENT` /
`AGENT【调用工具】` 这类前缀；本轮最终回答用终端默认前景色（白色）输出。
"""

from __future__ import annotations

import json
import time
from typing import Any

from rich.text import Text

from .render import console

#: 前缀加粗但仍为灰色；正文统一 dim，和白色的最终回答区分开。
_ROLE_STYLE = "bold dim"
_BODY_STYLE = "dim"

PREFIX_AGENT = "AGENT"
PREFIX_CALL = "AGENT【调用工具】"
PREFIX_RESULT = "AGENT【工具结果】"
PREFIX_ERROR = "AGENT【工具错误】"
PREFIX_USER = "用户"

#: 各工具最值得展示的入参；按优先级最多取两个，长文本入参（如 edit_file 的正文）不展开。
_ARG_KEYS: dict[str, tuple[str, ...]] = {
    "read_file": ("path", "file_path"),
    "write_file": ("path", "file_path"),
    "edit_file": ("path", "file_path"),
    "delete": ("path", "file_path"),
    "ls": ("path",),
    "glob": ("pattern", "path"),
    "grep": ("pattern", "path"),
}
_FALLBACK_ARG_KEYS = ("path", "file_path", "pattern", "command", "query", "url")

#: 单行上限：调用行与结果预览都截断，避免一次工具把终端刷满。
_MAX_CALL = 96
_MAX_PREVIEW = 76


def print_log(prefix: str, body: str) -> None:
    """灰色过程行：`前缀 + 两个空格 + 正文`。"""
    line = Text()
    line.append(prefix, style=_ROLE_STYLE)
    line.append("  ", style=_BODY_STYLE)
    line.append(body, style=_BODY_STYLE)
    console.print(line)


def print_user_input(text: str) -> None:
    """回显本轮用户输入，与智能体过程日志同属灰色。"""
    print_log(PREFIX_USER, text)


class TraceRenderer:
    """按轮实例化；调用方在每个模型 token 与工具事件上驱动它。"""

    def __init__(self) -> None:
        self._step: Any = None
        self._steps = 0
        self._started = time.perf_counter()
        self._call_started: dict[str, float] = {}
        self._call_count = 0
        # 每个 langgraph_step 的用量取各 chunk 的最大值：不同供应商分别在
        # 首块（input）与尾块（output）上报，逐块累加会重复计数。
        self._usage: dict[Any, dict[str, int]] = {}
        # 模型文本先缓冲：确认后面还有工具调用才按中间输出打灰色，
        # 本轮最后一条模型消息才作为最终回答用默认色输出。
        self._pending: list[str] = []

    def on_model_chunk(self, chunk: Any, meta: dict[str, Any]) -> None:
        """模型节点收到 token：步骤切换时先收尾上一段，再打步骤标题。"""
        step = meta.get("langgraph_step")
        if step != self._step:
            self._step = step
            self._steps += 1
            # 能进入下一步说明上一条模型消息已经引出工具调用，是中间输出。
            self._flush(intermediate=True)
            print_log(PREFIX_AGENT, f"步骤 {self._steps} · 模型推理")
        text = _chunk_text(chunk)
        if text:
            self._pending.append(text)
        self._absorb_usage(chunk)

    def on_tool_event(self, payload: Any) -> None:
        """`tools` 流事件：开始打调用行，结束打结果行。"""
        if not isinstance(payload, dict):
            return
        call_id = str(payload.get("tool_call_id") or "")
        event = payload.get("event")
        if event == "tool-started":
            # 工具开始执行，前一模型消息的文本即中间推理。
            self._flush(intermediate=True)
            self._call_started[call_id] = time.perf_counter()
            self._call_count += 1
            self._print_call(str(payload.get("tool_name") or "tool"), payload.get("input"))
        elif event == "tool-finished":
            self._print_result(payload.get("output"), call_id=call_id)
        elif event == "tool-error":
            body = _truncate(_one_line(str(payload.get("message") or "未知错误")), _MAX_CALL)
            print_log(PREFIX_ERROR, f"× {body} · {self._elapsed(call_id):.2f}s")

    def finish(self) -> None:
        """本轮收尾：最后一段模型文本作为最终回答，然后一行灰色统计。"""
        self._flush(intermediate=False)
        parts = [f"{self._steps} 步"]
        if self._call_count:
            parts.append(f"{self._call_count} 次工具调用")
        tokens = sum(bucket["input"] + bucket["output"] for bucket in self._usage.values())
        if tokens:
            parts.append(f"{tokens:,} tokens")
        parts.append(f"{time.perf_counter() - self._started:.1f}s")
        print_log(PREFIX_AGENT, "完成 · " + " · ".join(parts))

    # ---------- 内部 ----------

    def _flush(self, *, intermediate: bool) -> None:
        """把缓冲的模型文本打出来；`intermediate` 为假表示最终回答。"""
        text = "".join(self._pending).strip()
        self._pending.clear()
        if not text:
            return
        if intermediate:
            print_log(PREFIX_AGENT, text)
        else:
            # 终端默认前景色：暗色主题下即白色，且亮色主题不会看不见。
            console.print(text, markup=False, highlight=False)

    def _print_call(self, name: str, payload: Any) -> None:
        detail = format_tool_args(name, payload)
        body = name if not detail else f"{name}  {_truncate(detail, _MAX_CALL)}"
        print_log(PREFIX_CALL, body)

    def _print_result(self, output: Any, *, call_id: str) -> None:
        ok = getattr(output, "status", "success") != "error"
        preview, extra = _preview(_output_text(output))
        body = ("√ " if ok else "× ") + (preview or ("完成" if ok else "失败"))
        stats = [item for item in (extra, f"{self._elapsed(call_id):.2f}s") if item]
        body += " · " + " · ".join(stats)
        print_log(PREFIX_RESULT, body)

    def _elapsed(self, call_id: str) -> float:
        started = self._call_started.pop(call_id, None)
        return 0.0 if started is None else time.perf_counter() - started

    def _absorb_usage(self, chunk: Any) -> None:
        usage = getattr(chunk, "usage_metadata", None)
        if not isinstance(usage, dict):
            return
        bucket = self._usage.setdefault(self._step, {"input": 0, "output": 0})
        bucket["input"] = max(bucket["input"], _as_int(usage.get("input_tokens")))
        bucket["output"] = max(bucket["output"], _as_int(usage.get("output_tokens")))


def format_tool_args(name: str, payload: Any) -> str:
    """把入参压成 `key=value` 片段；没有可读字段时返回空串。"""
    if isinstance(payload, str):
        return _truncate(_one_line(payload), _MAX_CALL)
    if not isinstance(payload, dict):
        return ""
    keys = _ARG_KEYS.get(name, _FALLBACK_ARG_KEYS)
    picked: list[str] = []
    for key in keys:
        if len(picked) == 2:
            break
        value = payload.get(key)
        if value in (None, "", [], {}):
            continue
        picked.append(f"{key}={_short_value(value)}")
    return "  ".join(picked)


def _chunk_text(chunk: Any) -> str:
    """兼容 `str` 与内容块列表两种 `content` 形态。"""
    content = getattr(chunk, "content", "")
    if isinstance(content, str):
        return content
    parts: list[str] = []
    for block in content or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") in {"text", "text_delta"}:
            parts.append(str(block.get("text", "")))
    return "".join(parts)


def _short_value(value: Any) -> str:
    if isinstance(value, str):
        return _truncate(_one_line(value), 56)
    try:
        dumped = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        dumped = str(value)
    return _truncate(_one_line(dumped), 56)


def _output_text(output: Any) -> str:
    """兼容 `str`、`ToolMessage` 与内容块列表三种返回形态。"""
    content = getattr(output, "content", output)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text", "")))
            else:
                parts.append(str(block))
        return "".join(parts)
    return "" if content is None else str(content)


def _preview(text: str) -> tuple[str, str]:
    """取首个非空行做预览，其余行汇总成 `+N 行`。"""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    if not lines:
        return "", ""
    extra = f"+{len(lines) - 1} 行" if len(lines) > 1 else ""
    return _truncate(lines[0], _MAX_PREVIEW), extra


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _truncate(text: str, limit: int = 60) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _as_int(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0
