"""`--trace` 逐步渲染：模型步骤、工具调用与结果。

过程信息（步骤、推理、工具调用与结果）统一用图标打头、灰色正文，按层级缩进；
本轮最终回答用终端默认前景色（白色）输出。
"""

from __future__ import annotations

import json
import time
from typing import Any

from rich.text import Text

from g_ai_coding_agent.agents import DETAIL_KEYS

from .render import (
    ICON_DONE,
    ICON_FAIL,
    ICON_NOTE,
    ICON_OK,
    ICON_REPLY,
    ICON_STEP,
    ICON_USER,
    ReasoningStream,
    chunk_reasoning,
    chunk_text,
    console,
    print_event,
    print_exec_output,
    print_markdown,
    tool_line,
)

#: 步骤标题；正文统一 dim，和白色的最终回答区分开。
_STEP_ICON_STYLE = "bold cyan"
_STEP_LABEL_STYLE = "bold dim"
_BODY_STYLE = "dim"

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

#: 单行上限：调用行与结果预览都截断，避免一次工具把终端刷满。
_MAX_CALL = 96
_MAX_PREVIEW = 76


def print_user_input(text: str) -> None:
    """回显本轮用户输入，用绿色与智能体的过程日志区分。"""
    print_event(
        ICON_USER,
        "用户",
        text,
        icon_style="bold green",
        label_style="bold green",
        body_style="",
    )


class TraceRenderer:
    """按轮实例化；调用方在每个模型 token 与工具事件上驱动它。"""

    def __init__(self) -> None:
        self._step: Any = None
        self._steps = 0
        self._started = time.perf_counter()
        self._call_started: dict[str, float] = {}
        self._call_names: dict[str, str] = {}
        self._call_count = 0
        # 每个 langgraph_step 的用量取各 chunk 的最大值：不同供应商分别在
        # 首块（input）与尾块（output）上报，逐块累加会重复计数。
        self._usage: dict[Any, dict[str, int]] = {}
        # 模型文本先缓冲：确认后面还有工具调用才按中间输出打灰色，
        # 本轮最后一条模型消息才作为最终回答用默认色输出。
        self._pending: list[str] = []
        # 思考内容不回放给模型，也不参与「最终回答」的判定，流到即打。
        self._thinking = ReasoningStream()
        # `custom` 流给的是行增量，偶尔最后一行没有换行符，先攒着等下一次。
        self._exec_pending = ""

    def on_model_chunk(self, chunk: Any, meta: dict[str, Any]) -> None:
        """模型节点收到 token：步骤切换时先收尾上一段，再打步骤标题。"""
        step = meta.get("langgraph_step")
        if step != self._step:
            self._step = step
            self._steps += 1
            # 能进入下一步说明上一条模型消息已经引出工具调用，是中间输出。
            self._thinking.finish()
            self._flush(intermediate=True)
            print_event(
                ICON_STEP,
                "智能体",
                f"步骤 {self._steps} · 模型推理",
                icon_style=_STEP_ICON_STYLE,
                label_style=_STEP_LABEL_STYLE,
                body_style=_BODY_STYLE,
            )
        reasoning = chunk_reasoning(chunk)
        if reasoning:
            self._thinking.feed(reasoning)
        text = chunk_text(chunk)
        if text:
            self._thinking.finish()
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
            self._thinking.finish()
            self._flush(intermediate=True)
            self._call_started[call_id] = time.perf_counter()
            self._call_count += 1
            self._call_names[call_id] = str(payload.get("tool_name") or "tool")
            self._print_call(str(payload.get("tool_name") or "tool"), payload.get("input"))
        elif event == "tool-finished":
            self._print_result(payload.get("output"), call_id=call_id)
        elif event == "tool-error":
            body = _truncate(_one_line(str(payload.get("message") or "未知错误")), _MAX_CALL)
            name = self._call_names.pop(call_id, "tool")
            line = Text()
            line.append(f"{ICON_FAIL} ", style="bold red")
            line.append(name, style="red")
            line.append(f"  {body}", style="dim red")
            line.append(f" · {self._elapsed(call_id):.2f}s", style="dim red")
            console.print(line)

    def on_exec_output(self, payload: Any) -> None:
        """`custom` 流的命令输出增量：按行打成缩进的灰色行，与普通模式一致。"""
        if not isinstance(payload, dict) or payload.get("kind") != "exec-output":
            return
        delta = payload.get("delta")
        if not isinstance(delta, str) or not delta:
            return
        self._exec_pending += delta
        while "\n" in self._exec_pending:
            line, self._exec_pending = self._exec_pending.split("\n", 1)
            print_exec_output(line)

    def finish(self) -> None:
        """本轮收尾：最后一段模型文本作为最终回答，然后一行灰色统计。"""
        self._thinking.finish()
        if self._exec_pending:
            print_exec_output(self._exec_pending)
            self._exec_pending = ""
        self._flush(intermediate=False)
        parts = [f"{self._steps} 步"]
        if self._call_count:
            parts.append(f"{self._call_count} 次工具调用")
        tokens = sum(bucket["input"] + bucket["output"] for bucket in self._usage.values())
        if tokens:
            parts.append(f"{tokens:,} tokens")
        parts.append(f"{time.perf_counter() - self._started:.1f}s")
        print_event(
            ICON_DONE,
            "完成",
            " · ".join(parts),
            icon_style="bold green",
            label_style="bold",
            body_style=_BODY_STYLE,
        )

    # ---------- 内部 ----------

    def _flush(self, *, intermediate: bool) -> None:
        """把缓冲的模型文本打出来；`intermediate` 为假表示最终回答。"""
        text = "".join(self._pending).strip()
        self._pending.clear()
        if not text:
            return
        if intermediate:
            print_event(ICON_NOTE, body=text, icon_style="dim")
        else:
            # 最终回答按 Markdown 渲染；过程行保持灰色原文，避免样式打架。
            print_event(ICON_REPLY, "生成回答", icon_style="bold cyan", label_style="bold")
            print_markdown(text)

    def _print_call(self, name: str, payload: Any) -> None:
        detail = format_tool_args(name, payload)
        console.print(tool_line(name, _truncate(detail, _MAX_CALL) if detail else ""))

    def _print_result(self, output: Any, *, call_id: str) -> None:
        ok = getattr(output, "status", "success") != "error"
        name = self._call_names.pop(call_id, "tool")
        preview, extra = _preview(_output_text(output))
        body = preview or ("完成" if ok else "失败")
        stats = [item for item in (extra, f"{self._elapsed(call_id):.2f}s") if item]
        line = Text()
        line.append(f"{ICON_OK if ok else ICON_FAIL} ", style="bold green" if ok else "bold red")
        line.append(name, style="cyan" if ok else "red")
        line.append(f"  {body}", style=_BODY_STYLE if ok else "dim red")
        if stats:
            line.append(" · " + " · ".join(stats), style=_BODY_STYLE)
        console.print(line)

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
    keys = _ARG_KEYS.get(name, DETAIL_KEYS)
    picked: list[str] = []
    for key in keys:
        if len(picked) == 2:
            break
        value = payload.get(key)
        if value in (None, "", [], {}):
            continue
        picked.append(f"{key}={_short_value(value)}")
    return "  ".join(picked)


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
