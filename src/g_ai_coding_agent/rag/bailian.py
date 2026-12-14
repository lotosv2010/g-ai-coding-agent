"""阿里云百炼知识库管理：文档上传、索引创建与追加、任务查询、删除。

- 走 OpenAPI SDK `alibabacloud-bailian20231229`（AccessKey 签名），只在 `gaca kb` 命令组使用；
  检索链路仍走 `rag/search.py`（只读，Bearer API Key）。
- 本模块不 import `deepagents` / `agents` / `mcps`，SDK 在首次调用时才导入，
  不用 `gaca kb` 的会话不付 `apscheduler`、`websocket-client` 等传递依赖的 import 成本。
- 规格见 `docs/specs/014-bailian-knowledge-base-admin.md`。
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from g_ai_coding_agent.config import Settings
from g_ai_coding_agent.config.defaults import (
    BAILIAN_ENDPOINT,
    BAILIAN_INDEX_SINK_TYPE,
    BAILIAN_INDEX_SOURCE_TYPE,
    BAILIAN_INDEX_STRUCTURE_TYPE,
    BAILIAN_JOB_DONE_STATUSES,
    BAILIAN_JOB_FAILED_STATUSES,
    BAILIAN_JOB_POLL_INTERVAL_SECONDS,
    BAILIAN_JOB_TIMEOUT_SECONDS,
    BAILIAN_PARSER,
    BAILIAN_UPLOAD_TIMEOUT_SECONDS,
)

__all__ = [
    "BailianClient",
    "BailianConfigError",
    "BailianError",
    "FileInfo",
    "IndexInfo",
    "IndexJob",
    "IndexPage",
    "JobDocument",
    "UploadedFile",
    "build_bailian_client",
]

logger = logging.getLogger(__name__)

#: `code` 取这些值视为成功；其余值都按错误处理，消息里原样带出。
_SUCCESS_CODES = {"", "success", "ok", "200"}


class BailianError(RuntimeError):
    """知识库管理调用失败；消息已整理成可直接展示给用户的中文。"""


class BailianConfigError(BailianError):
    """缺少凭据或业务空间，请求尚未发出。"""


@dataclass(frozen=True, slots=True)
class IndexInfo:
    """一个知识库索引；`document_ids` 是索引里已有的文档 ID。"""

    id: str
    name: str
    description: str | None = None
    document_ids: tuple[str, ...] = ()

    @property
    def document_count(self) -> int:
        return len(self.document_ids)


@dataclass(frozen=True, slots=True)
class IndexPage:
    """`list_indices` 的一页结果。"""

    indices: list[IndexInfo]
    total: int
    page_number: int
    page_size: int


@dataclass(frozen=True, slots=True)
class FileInfo:
    """`describe_file` 的文档解析状态。"""

    file_id: str
    file_name: str | None = None
    file_type: str | None = None
    size_in_bytes: int = 0
    status: str | None = None


@dataclass(frozen=True, slots=True)
class UploadedFile:
    """一次「租约 + PUT + 登记」的结果。"""

    file_id: str
    file_name: str
    size_in_bytes: int
    lease_id: str
    parser: str


@dataclass(frozen=True, slots=True)
class JobDocument:
    """索引任务里单篇文档的处理结果。"""

    doc_id: str
    doc_name: str | None = None
    status: str | None = None
    message: str | None = None


@dataclass(frozen=True, slots=True)
class IndexJob:
    """`get_index_job_status` 的一次快照。"""

    job_id: str
    status: str | None = None
    documents: tuple[JobDocument, ...] = ()


@dataclass(slots=True)
class BailianClient:
    """OpenAPI 客户端包装：一个实例复用同一个 SDK Client。"""

    access_key_id: str
    access_key_secret: str
    workspace_id: str
    upload_timeout: int = BAILIAN_UPLOAD_TIMEOUT_SECONDS
    _client: Any = field(default=None, init=False, repr=False)

    # ------------------------------------------------------------------ SDK

    def _sdk(self) -> Any:
        if self._client is None:
            from alibabacloud_bailian20231229.client import Client  # type: ignore[import-untyped]
            from alibabacloud_tea_openapi import models as open_api_models  # type: ignore[import-untyped]

            config = open_api_models.Config(
                access_key_id=self.access_key_id,
                access_key_secret=self.access_key_secret,
            )
            config.endpoint = BAILIAN_ENDPOINT
            self._client = Client(config)
        return self._client

    def _call(self, action: str, fn: Callable[..., Any], *args: Any) -> Any:
        """统一把 SDK / 网络异常翻成 `BailianError`，保留 code 与 HTTP 状态。"""
        try:
            return fn(*args)
        except BailianError:
            raise
        except Exception as exc:  # Tea 的异常类型随版本变化，按属性取值
            raise BailianError(_sdk_error(action, exc)) from exc

    def _body(self, action: str, response: Any) -> Any:
        """校验响应信封；`success` 在 AddFile 上是字符串，两种类型都兼容。"""
        body = getattr(response, "body", None)
        if body is None:
            raise BailianError(f"{action}失败：响应为空。")
        code = str(getattr(body, "code", "") or "").strip()
        message = str(getattr(body, "message", "") or "").strip()
        if code.lower() not in _SUCCESS_CODES:
            raise BailianError(f"{action}失败（{code}）：{message or '未知错误'}")
        if _is_false(getattr(body, "success", None)):
            raise BailianError(f"{action}失败：{message or '服务端返回 success=false'}")
        return body

    # -------------------------------------------------------------- 查询

    def list_indices(
        self,
        *,
        page_number: int = 1,
        page_size: int = 20,
        name: str | None = None,
    ) -> IndexPage:
        """列出业务空间里的索引；分页入参在接口里是字符串。"""
        models = _models()

        request = models.ListIndicesRequest(
            page_number=str(max(1, page_number)),
            page_size=str(max(1, page_size)),
            index_name=name or None,
        )
        response = self._call("列出知识库", self._sdk().list_indices, self.workspace_id, request)
        data = self._body("列出知识库", response).data
        indices = [
            IndexInfo(
                id=str(item.id or ""),
                name=str(item.name or ""),
                description=_text(item.description),
                document_ids=tuple(str(doc) for doc in (item.document_ids or ())),
            )
            for item in ((data.indices or ()) if data else ())
        ]
        return IndexPage(
            indices=indices,
            total=_int(data.total_count, len(indices)) if data else len(indices),
            page_number=_int(data.page_number, page_number) if data else page_number,
            page_size=_int(data.page_size, page_size) if data else page_size,
        )

    def describe_file(self, file_id: str) -> FileInfo:
        """查文档的解析状态；`describe_file` 不带请求对象，直接传 file_id。"""
        response = self._call("查询文档", self._sdk().describe_file, self.workspace_id, file_id)
        data = self._body("查询文档", response).data
        if data is None:
            raise BailianError("查询文档失败：响应缺少 data。")
        return FileInfo(
            file_id=str(data.file_id or file_id),
            file_name=_text(data.file_name),
            file_type=_text(data.file_type),
            size_in_bytes=_int(data.size_in_bytes, 0),
            status=_text(data.status),
        )

    # -------------------------------------------------------------- 上传

    def upload_file(
        self,
        path: Path,
        *,
        category_id: str,
        parser: str = BAILIAN_PARSER,
    ) -> UploadedFile:
        """申请租约 → PUT 原始字节到租约地址 → 登记为百炼文档。"""
        if not path.is_file():
            raise BailianError(f"文件不存在：{path}")
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise BailianError(f"读取文件失败：{path}（{exc}）") from exc
        if not data:
            raise BailianError(f"文件为空：{path}")

        models = _models()

        lease_request = models.ApplyFileUploadLeaseRequest(
            file_name=path.name,
            md_5=hashlib.md5(data).hexdigest(),
            size_in_bytes=str(len(data)),
        )
        lease_response = self._call(
            "申请上传租约",
            self._sdk().apply_file_upload_lease,
            category_id,
            self.workspace_id,
            lease_request,
        )
        lease = self._body("申请上传租约", lease_response).data
        param = getattr(lease, "param", None) if lease else None
        if lease is None or param is None or not param.url:
            raise BailianError("申请上传租约失败：响应缺少上传地址。")

        lease_id = str(lease.file_upload_lease_id or "")
        self._put_file(param, data)

        add_response = self._call(
            "登记文档",
            self._sdk().add_file,
            self.workspace_id,
            models.AddFileRequest(
                category_id=category_id,
                lease_id=lease_id,
                parser=parser,
            ),
        )
        added = self._body("登记文档", add_response).data
        if added is None or not added.file_id:
            raise BailianError("登记文档失败：响应缺少 file_id。")
        return UploadedFile(
            file_id=str(added.file_id),
            file_name=path.name,
            size_in_bytes=len(data),
            lease_id=lease_id,
            parser=str(added.parser or parser),
        )

    def _put_file(self, param: Any, data: bytes) -> None:
        """租约的 url / method / headers 原样使用，不额外加 OSS 参数。"""
        import httpx

        method = str(getattr(param, "method", None) or "PUT").upper()
        headers = dict(getattr(param, "headers", None) or {})
        try:
            with httpx.Client(timeout=self.upload_timeout) as client:
                response = client.request(
                    method,
                    str(param.url),
                    headers=headers,
                    content=data,
                )
        except httpx.HTTPError as exc:
            raise BailianError(f"上传文件失败：{exc}") from exc
        if response.status_code >= 400:
            detail = response.text.strip().replace("\n", " ")[:200]
            raise BailianError(f"上传文件失败（HTTP {response.status_code}）：{detail}")

    # -------------------------------------------------------------- 索引

    def create_index(
        self,
        name: str,
        *,
        document_ids: Sequence[str] = (),
        description: str | None = None,
    ) -> str:
        """创建索引，返回索引 ID；没有初始文档时不发 `document_ids` 字段。"""
        clean = name.strip()
        if not clean:
            raise BailianError("知识库名称不能为空。")

        models = _models()

        response = self._call(
            "创建知识库",
            self._sdk().create_index,
            self.workspace_id,
            models.CreateIndexRequest(
                name=clean,
                sink_type=BAILIAN_INDEX_SINK_TYPE,
                source_type=BAILIAN_INDEX_SOURCE_TYPE,
                structure_type=BAILIAN_INDEX_STRUCTURE_TYPE,
                document_ids=list(document_ids) or None,
                description=(description or "").strip() or None,
            ),
        )
        data = self._body("创建知识库", response).data
        if data is None or not data.id:
            raise BailianError("创建知识库失败：响应缺少索引 ID。")
        return str(data.id)

    def submit_index_job(self, index_id: str) -> str:
        """对索引全量建链，返回任务 ID。"""
        models = _models()

        response = self._call(
            "提交建索引任务",
            self._sdk().submit_index_job,
            self.workspace_id,
            models.SubmitIndexJobRequest(index_id=index_id),
        )
        data = self._body("提交建索引任务", response).data
        if data is None or not data.id:
            raise BailianError("提交建索引任务失败：响应缺少任务 ID。")
        return str(data.id)

    def add_documents(self, index_id: str, document_ids: Sequence[str]) -> str:
        """向已有索引追加文档，返回任务 ID；文档 ID 为空直接报错。"""
        ids = [str(doc).strip() for doc in document_ids if str(doc).strip()]
        if not ids:
            raise BailianError("文档 ID 不能为空。")

        models = _models()

        response = self._call(
            "提交追加任务",
            self._sdk().submit_index_add_documents_job,
            self.workspace_id,
            models.SubmitIndexAddDocumentsJobRequest(
                index_id=index_id,
                document_ids=ids,
                source_type=BAILIAN_INDEX_SOURCE_TYPE,
            ),
        )
        data = self._body("提交追加任务", response).data
        if data is None or not data.id:
            raise BailianError("提交追加任务失败：响应缺少任务 ID。")
        return str(data.id)

    def get_job_status(
        self,
        index_id: str,
        job_id: str,
        *,
        page_number: int = 1,
        page_size: int = 50,
    ) -> IndexJob:
        """查一次索引任务状态。"""
        models = _models()

        response = self._call(
            "查询索引任务",
            self._sdk().get_index_job_status,
            self.workspace_id,
            models.GetIndexJobStatusRequest(
                index_id=index_id,
                job_id=job_id,
                page_number=max(1, page_number),
                page_size=max(1, page_size),
            ),
        )
        data = self._body("查询索引任务", response).data
        if data is None:
            raise BailianError(f"查询索引任务 {job_id} 失败：响应缺少 data。")
        documents = tuple(
            JobDocument(
                doc_id=str(doc.doc_id or ""),
                doc_name=_text(doc.doc_name),
                status=_text(doc.status),
                message=_text(doc.message) or _text(doc.code),
            )
            for doc in (data.documents or ())
        )
        return IndexJob(
            job_id=str(data.job_id or job_id),
            status=_text(data.status),
            documents=documents,
        )

    def wait_job(
        self,
        index_id: str,
        job_id: str,
        *,
        interval: int = BAILIAN_JOB_POLL_INTERVAL_SECONDS,
        timeout: int = BAILIAN_JOB_TIMEOUT_SECONDS,
        on_status: Callable[[IndexJob], None] | None = None,
    ) -> IndexJob:
        """轮询到终态；成功返回快照，失败或超时抛 `BailianError`。"""
        deadline = time.monotonic() + max(1, timeout)
        while True:
            job = self.get_job_status(index_id, job_id)
            state = (job.status or "").upper()
            if state in BAILIAN_JOB_DONE_STATUSES:
                return job
            if state in BAILIAN_JOB_FAILED_STATUSES:
                raise BailianError(f"索引任务 {job_id} 失败：{_job_detail(job)}")
            if on_status is not None:
                on_status(job)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BailianError(
                    f"索引任务 {job_id} 超时（{timeout}s），当前状态 {state or '未知'}；"
                    f"可用 `gaca kb status <索引> {job_id}` 再查。"
                )
            time.sleep(min(max(1, interval), remaining))

    # -------------------------------------------------------------- 删除

    def delete_documents(self, index_id: str, document_ids: Sequence[str]) -> list[str]:
        """从索引删除文档（不删文档本身），返回实际删除的文档 ID。"""
        ids = [str(doc).strip() for doc in document_ids if str(doc).strip()]
        if not ids:
            raise BailianError("文档 ID 不能为空。")

        models = _models()

        response = self._call(
            "删除索引文档",
            self._sdk().delete_index_document,
            self.workspace_id,
            models.DeleteIndexDocumentRequest(index_id=index_id, document_ids=ids),
        )
        data = self._body("删除索引文档", response).data
        deleted = getattr(data, "deleted_document", None) if data else None
        return [str(doc) for doc in (deleted or ids)]

    def delete_index(self, index_id: str) -> None:
        """删除整个知识库索引；不可恢复。"""
        models = _models()

        response = self._call(
            "删除知识库",
            self._sdk().delete_index,
            self.workspace_id,
            models.DeleteIndexRequest(index_id=index_id),
        )
        self._body("删除知识库", response)


def build_bailian_client(settings: Settings) -> BailianClient:
    """按配置构造管理客户端；缺凭据时抛 `BailianConfigError`，不发网络请求。

    只看 AccessKey 与业务空间，不看 `rag_enabled`：管理动作与检索开关互相独立。
    """
    access_key_id = (settings.rag_access_key_id or "").strip()
    access_key_secret = (
        settings.rag_access_key_secret.get_secret_value().strip()
        if settings.rag_access_key_secret
        else ""
    )
    workspace_id = (settings.rag_workspace_id or "").strip()
    missing = [
        name
        for name, value in (
            ("rag_access_key_id", access_key_id),
            ("rag_access_key_secret", access_key_secret),
            ("rag_workspace_id", workspace_id),
        )
        if not value
    ]
    if missing:
        raise BailianConfigError(
            "知识库管理未配置：缺少 "
            + "、".join(missing)
            + "；在 `gaca init` 的「知识库」项里补全，或设置对应 `GAI_*` 环境变量。"
        )
    return BailianClient(
        access_key_id=access_key_id,
        access_key_secret=access_key_secret,
        workspace_id=workspace_id,
    )


def _models() -> Any:
    """延迟导入生成模型：SDK 没有 py.typed，且不用 `gaca kb` 的会话不该付 import 成本。"""
    from alibabacloud_bailian20231229 import models  # type: ignore[import-untyped]

    return models


def _job_detail(job: IndexJob) -> str:
    """把失败任务的文档级原因拼成一行，便于直接判断是哪篇文档出的问题。"""
    failed = [
        doc for doc in job.documents if (doc.status or "").upper() in BAILIAN_JOB_FAILED_STATUSES
    ]
    if not failed:
        return f"状态 {job.status or '未知'}"
    return "；".join(
        f"{doc.doc_name or doc.doc_id or '未知文档'}"
        + (f"（{doc.message}）" if doc.message else "")
        for doc in failed
    )


def _sdk_error(action: str, exc: Exception) -> str:
    """从 Tea 异常里取 code / message / HTTP 状态，取不到的按 `str(exc)` 兜底。"""
    code = str(getattr(exc, "code", "") or "").strip()
    message = str(getattr(exc, "message", "") or "").strip() or str(exc).strip()
    status = getattr(exc, "status_code", None)
    head = f"{action}失败"
    if code:
        head += f"（{code}"
        head += f"，HTTP {status}）" if status else "）"
    elif status:
        head += f"（HTTP {status}）"
    return f"{head}：{message or '未知错误'}"


def _is_false(value: Any) -> bool:
    """`success` 可能是 bool 或字符串（AddFile 返回字符串）。"""
    if isinstance(value, bool):
        return value is False
    if isinstance(value, str):
        return value.strip().lower() in {"false", "0"}
    return False


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
