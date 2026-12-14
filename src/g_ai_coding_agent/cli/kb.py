"""`gaca kb`：百炼知识库的写侧管理（上传 / 建索引 / 追加 / 删除）。

- 只在 CLI 使用；Agent 侧仍只有只读的 `kb_search` / `kb_list`（`servers/rag.py`）。
- 凭据与业务空间沿用检索那份配置：`rag_access_key_id` / `rag_access_key_secret` /
  `rag_workspace_id`，类目 ID 用 `rag_category_id`。
- 索引参数既接受索引 ID，也接受 `rag_knowledge_bases` 里的别名。
- 规格见 `docs/specs/014-bailian-knowledge-base-admin.md`。
"""

from __future__ import annotations

from pathlib import Path
from typing import NoReturn

import typer
from rich.table import Table

from g_ai_coding_agent.config import get_settings
from g_ai_coding_agent.config.defaults import BAILIAN_PARSER
from g_ai_coding_agent.rag.bailian import (
    BailianClient,
    BailianConfigError,
    BailianError,
    IndexInfo,
    IndexJob,
    build_bailian_client,
)

from .render import console, print_error, print_info

__all__ = ["kb_app"]

#: 与 `main.HELP_OPTS` 相同；Typer 的 context_settings 不向子命令下传。
HELP_OPTS = {"help_option_names": ["-h", "--help"]}

#: `gaca kb -h` 末尾的用法示例；rich 会把方括号当标记，所以这里不用方括号。
EXAMPLES = """\
示例:
  # 列出业务空间里的知识库，拿到索引 ID:
  gaca kb list

  # 上传本地 PDF 并追加到已有索引，等建链完成:
  gaca kb upload 报告.pdf --index kb-xxxxxxxx --wait

  # 用上传得到的 file_id 建一个新知识库:
  gaca kb create 产品手册 -f file-xxxxxxxx --wait

  # 查一次索引任务的状态与每篇文档的结果:
  gaca kb status kb-xxxxxxxx job-xxxxxxxx

  # 从索引里移除文档（原文件仍保留）:
  gaca kb rm-doc kb-xxxxxxxx file-xxxxxxxx --yes

  # 删除整个知识库（不可恢复）:
  gaca kb rm kb-xxxxxxxx
"""


kb_app = typer.Typer(
    name="kb",
    help="管理百炼知识库：上传文档、建索引、追加文档、查任务、删除。",
    epilog=EXAMPLES,
    no_args_is_help=True,
    context_settings=HELP_OPTS,
)


@kb_app.command("list", context_settings=HELP_OPTS)
def list_command(
    page: int = typer.Option(1, "--page", min=1, help="页码，从 1 开始。"),
    size: int = typer.Option(20, "--size", min=1, max=100, help="每页条数。"),
    name: str | None = typer.Option(None, "--name", help="按知识库名称过滤。"),
) -> None:
    """列出业务空间里的知识库索引。"""
    client = _client()
    try:
        result = client.list_indices(page_number=page, page_size=size, name=name)
    except BailianError as exc:
        _fail(str(exc))

    if not result.indices:
        print_info("业务空间里没有知识库索引。")
        return
    table = Table(box=None, header_style="bold")
    table.add_column("索引 ID", overflow="fold")
    table.add_column("名称", overflow="fold")
    table.add_column("文档", justify="right")
    table.add_column("说明", overflow="fold")
    for item in result.indices:
        table.add_row(item.id, item.name or "-", str(item.document_count), item.description or "")
    console.print(table)
    print_info(f"共 {result.total} 个（第 {result.page_number} 页，每页 {result.page_size} 条）")


@kb_app.command("status", context_settings=HELP_OPTS)
def status_command(
    index: str = typer.Argument(..., help="索引 ID 或知识库别名。"),
    job: str | None = typer.Argument(None, help="索引任务 ID；省略时打印索引概览。"),
    page: int = typer.Option(1, "--page", min=1, help="任务文档页码。"),
    size: int = typer.Option(50, "--size", min=1, max=100, help="任务文档每页条数。"),
) -> None:
    """查索引任务状态；不给任务 ID 时打印索引概览。"""
    index_id = _resolve_index(index)
    client = _client()

    if job is not None:
        try:
            snapshot = client.get_job_status(index_id, job, page_number=page, page_size=size)
        except BailianError as exc:
            _fail(str(exc))
        _print_job(snapshot)
        return

    try:
        result = client.list_indices(page_number=1, page_size=100)
    except BailianError as exc:
        _fail(str(exc))
    match = next((item for item in result.indices if item.id == index_id), None)
    if match is None:
        print_info(f"未在业务空间里找到索引 {index_id}；用 `gaca kb list` 查看可用索引。")
        return
    _print_index(match)


@kb_app.command("upload", context_settings=HELP_OPTS)
def upload_command(
    file: Path = typer.Argument(  # noqa: B008 - Typer 的写法就是「默认值即声明」
        ...,
        help="要上传的本地文件。",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        resolve_path=True,
    ),
    category: str | None = typer.Option(
        None, "--category", "-c", help="文档类目 ID；缺省取配置里的 rag_category_id。"
    ),
    parser: str = typer.Option(BAILIAN_PARSER, "--parser", help="文档解析器。"),
    index: str | None = typer.Option(
        None, "--index", "-i", help="上传后追加到该索引（ID 或别名）。"
    ),
    wait: bool = typer.Option(False, "--wait", help="追加后轮询任务直到完成。"),
) -> None:
    """上传本地文件并登记为百炼文档，打印 file_id。"""
    category_id = (category or get_settings().rag_category_id or "").strip()
    if not category_id:
        _fail("未配置文档类目 ID：用 `--category` 指定，或在 `gaca init` 里填写文档类目 ID。")

    client = _client()
    try:
        uploaded = client.upload_file(file, category_id=category_id, parser=parser)
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已上传 {uploaded.file_name}（{uploaded.size_in_bytes} 字节）")
    print_info(f"file_id：{uploaded.file_id}")

    if index is None:
        print_info(
            f"下一步：`gaca kb create <名称> -f {uploaded.file_id}` "
            f"或 `gaca kb add <索引> {uploaded.file_id}`。"
        )
        return

    index_id = _resolve_index(index)
    try:
        job_id = client.add_documents(index_id, [uploaded.file_id])
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已提交追加任务 {job_id} → 索引 {index_id}")
    if wait:
        _wait(client, index_id, job_id)


@kb_app.command("create", context_settings=HELP_OPTS)
def create_command(
    name: str = typer.Argument(..., help="知识库名称。"),
    file: list[str] | None = typer.Option(  # noqa: B008
        None, "--file", "-f", help="初始文档 ID，可重复。"
    ),
    description: str | None = typer.Option(None, "--description", "-d", help="知识库说明。"),
    wait: bool = typer.Option(False, "--wait", help="提交建索引任务并轮询到完成。"),
) -> None:
    """创建一个知识库索引。"""
    if wait and not file:
        _fail("索引还没有文档，无法建索引；先用 `-f` 指定文档或 `gaca kb add` 追加后再提交。")

    client = _client()
    try:
        index_id = client.create_index(name, document_ids=file or (), description=description)
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已创建索引 {index_id}（{name}）")

    if not wait:
        print_info(
            f"下一步：`gaca kb add {index_id} <file_id…>` 追加文档，"
            f"或 `gaca kb status {index_id}` 查看。"
        )
        return

    try:
        job_id = client.submit_index_job(index_id)
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已提交建索引任务 {job_id}")
    _wait(client, index_id, job_id)


@kb_app.command("add", context_settings=HELP_OPTS)
def add_command(
    index: str = typer.Argument(..., help="索引 ID 或知识库别名。"),
    file: list[str] = typer.Argument(..., help="要追加的文档 ID，可给多个。"),  # noqa: B008
    wait: bool = typer.Option(False, "--wait", help="轮询任务直到完成。"),
) -> None:
    """把已有文档追加进索引。"""
    index_id = _resolve_index(index)
    client = _client()
    try:
        job_id = client.add_documents(index_id, file)
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已提交追加任务 {job_id} → 索引 {index_id}（{len(file)} 个文档）")
    if wait:
        _wait(client, index_id, job_id)


@kb_app.command("rm-doc", context_settings=HELP_OPTS)
def rm_doc_command(
    index: str = typer.Argument(..., help="索引 ID 或知识库别名。"),
    file: list[str] = typer.Argument(..., help="要移除的文档 ID，可给多个。"),  # noqa: B008
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认。"),
) -> None:
    """从索引里移除文档（原文件仍保留）。"""
    index_id = _resolve_index(index)
    if not yes and not typer.confirm(f"从索引 {index_id} 移除 {len(file)} 个文档？"):
        print_info("已取消。")
        raise typer.Exit()

    client = _client()
    try:
        deleted = client.delete_documents(index_id, file)
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已移除 {len(deleted)} 个文档：{'、'.join(deleted)}")


@kb_app.command("rm", context_settings=HELP_OPTS)
def rm_command(
    index: str = typer.Argument(..., help="索引 ID 或知识库别名。"),
    yes: bool = typer.Option(False, "--yes", "-y", help="跳过确认。"),
) -> None:
    """删除整个知识库索引；不可恢复。"""
    index_id = _resolve_index(index)
    if not yes and not typer.confirm(f"删除索引 {index_id}？此操作不可恢复。"):
        print_info("已取消。")
        raise typer.Exit()

    client = _client()
    try:
        client.delete_index(index_id)
    except BailianError as exc:
        _fail(str(exc))
    print_info(f"已删除索引 {index_id}。")


def _client() -> BailianClient:
    """按当前配置构造客户端；缺凭据时直接退出并列出缺哪几项。"""
    try:
        return build_bailian_client(get_settings())
    except BailianConfigError as exc:
        _fail(str(exc))


def _resolve_index(value: str) -> str:
    """索引参数既可以是 ID，也可以是 `rag_knowledge_bases` 里的别名。"""
    key = value.strip()
    if not key:
        _fail("索引 ID 不能为空。")
    return (get_settings().rag_knowledge_bases or {}).get(key, key)


def _wait(client: BailianClient, index_id: str, job_id: str) -> None:
    """轮询到终态；语气上把「等」和「结果」分开，长任务不至于看起来卡住。"""
    with console.status(f"等待索引任务 {job_id}…") as status:
        try:
            snapshot = client.wait_job(
                index_id,
                job_id,
                on_status=lambda item: status.update(
                    f"等待索引任务 {job_id}… 当前 {item.status or '未知'}"
                ),
            )
        except BailianError as exc:
            status.stop()
            _fail(str(exc))
    _print_job(snapshot)


def _print_index(index: IndexInfo) -> None:
    print_info(f"{index.name or '-'}（{index.id}）")
    print_info(f"文档数：{index.document_count}｜说明：{index.description or '-'}")
    if index.document_ids:
        print_info("文档 ID：" + "、".join(index.document_ids))


def _print_job(job: IndexJob) -> None:
    print_info(f"任务 {job.job_id}：{job.status or '未知'}")
    if not job.documents:
        return
    table = Table(box=None, header_style="bold")
    table.add_column("文档 ID", overflow="fold")
    table.add_column("名称", overflow="fold")
    table.add_column("状态")
    table.add_column("说明", overflow="fold")
    for doc in job.documents:
        table.add_row(doc.doc_id or "-", doc.doc_name or "-", doc.status or "-", doc.message or "")
    console.print(table)


def _fail(message: str) -> NoReturn:
    print_error(message)
    raise typer.Exit(code=1)
