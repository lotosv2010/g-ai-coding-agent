"""交互式 REPL：多轮对话、流式输出与斜杠命令。"""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from g_ai_coding_agent.llm import (
    ProviderConfigError,
    available_models,
    build_chat_model,
    resolve_model,
)

from .commands import HELP_TEXT, parse_command
from .render import console, print_banner, print_error, print_info, print_models


async def run_repl(model_name: str | None = None) -> None:
    """进入交互循环；`model_name` 可为别名、`provider:model` 或 None。"""
    try:
        model = build_chat_model(model_name)
        label = _model_label(model_name)
    except ProviderConfigError as exc:
        print_error(str(exc))
        print_info("运行 `gaca init` 重新配置后重试。")
        return

    print_banner(label)
    # MVP 会话历史只放内存，退出即丢失；持久化留待后续阶段。
    history: list[BaseMessage] = []
    current_name = model_name

    while True:
        try:
            # 提示符只用 ASCII：Windows 旧版控制台按 GBK 编码，特殊符号会报错。
            line = console.input("[bold cyan]> [/]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not line:
            continue

        if line.startswith("/"):
            command = parse_command(line)
            if command.kind == "exit":
                break
            if command.kind == "help":
                console.print(HELP_TEXT)
                continue
            if command.kind == "model":
                if not command.argument:
                    print_models(available_models(), current_name or label)
                    continue
                try:
                    model = build_chat_model(command.argument)
                except ProviderConfigError as exc:
                    print_error(str(exc))
                    continue
                current_name = command.argument
                label = _model_label(current_name)
                print_info(f"已切换模型：{label}")
                continue
            print_error(f"未知命令：{command.raw}（输入 /help 查看可用命令）")
            continue

        history.append(HumanMessage(content=line))
        try:
            reply = await _stream_reply(model, history)
        except ProviderConfigError as exc:
            history.pop()
            print_error(str(exc))
            continue
        except Exception as exc:  # noqa: BLE001 - 网络或供应商错误不该终止整个会话
            history.pop()
            print_error(f"请求失败：{exc}")
            continue
        history.append(AIMessage(content=reply))

    console.print("[dim]再见。[/]")


async def _stream_reply(model: BaseChatModel, messages: list[BaseMessage]) -> str:
    """逐块打印回复并返回完整文本；失败时由调用方回滚本轮输入。"""
    chunks: list[str] = []
    console.print()
    async for chunk in model.astream(messages):
        text = _chunk_text(chunk)
        if text:
            # soft_wrap：交给终端自然换行，避免逐块打印时在块边界断行。
            console.print(text, end="", markup=False, highlight=False, soft_wrap=True)
            chunks.append(text)
    console.print("\n")
    return "".join(chunks)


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


def _model_label(name: str | None) -> str:
    try:
        provider, model = resolve_model(name)
    except ProviderConfigError:
        return name or "未配置模型"
    return f"{provider}:{model}"
