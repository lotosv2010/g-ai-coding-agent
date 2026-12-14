"""默认值常量：同一个默认值被多处引用时集中放在这里，避免各层各写一份。

只存放纯常量，不 import 任何模块——`config` 位于依赖链最底层，各层都可直接引用。
"""

from __future__ import annotations

__all__ = [
    "BAILIAN_ENDPOINT",
    "BAILIAN_INDEX_SINK_TYPE",
    "BAILIAN_INDEX_SOURCE_TYPE",
    "BAILIAN_INDEX_STRUCTURE_TYPE",
    "BAILIAN_JOB_DONE_STATUSES",
    "BAILIAN_JOB_FAILED_STATUSES",
    "BAILIAN_JOB_POLL_INTERVAL_SECONDS",
    "BAILIAN_JOB_TIMEOUT_SECONDS",
    "BAILIAN_PARSER",
    "BAILIAN_UPLOAD_TIMEOUT_SECONDS",
    "DEEPSEEK_BASE_URL",
    "DEFAULT_APPROVAL",
    "DOCKER_IMAGE",
    "EXECUTE_TIMEOUT_SECONDS",
    "LIMA_INSTANCE",
    "LIMA_WORKDIR",
    "RAG_BASE_URL_TEMPLATE",
    "RAG_MAX_OUTPUT_CHARS",
    "RAG_TIMEOUT_SECONDS",
]

#: DeepSeek 的 OpenAI 兼容端点。
DEEPSEEK_BASE_URL = "https://api.deepseek.com/v1"

#: docker 执行器的默认镜像（自带 node / npm）。
DOCKER_IMAGE = "node:22-bookworm"

#: lima 执行器的默认实例名。
LIMA_INSTANCE = "gaca-sandbox"

#: lima 实例内的默认工作目录。
LIMA_WORKDIR = "/home/agent/workspace"

#: 单条命令的默认超时秒数。
EXECUTE_TIMEOUT_SECONDS = 120

#: 命令审批的默认策略（只有危险命令弹审批）。
DEFAULT_APPROVAL = "dangerous"

#: 百炼知识检索服务的 endpoint 模板；`{workspace_id}` 是业务空间 ID 子域。
#: 知识库目前只在华北2（北京）与新加坡可用，换地域改这里即可。
RAG_BASE_URL_TEMPLATE = "https://{workspace_id}.cn-beijing.maas.aliyuncs.com"

#: 单次知识库检索的超时秒数。
RAG_TIMEOUT_SECONDS = 30

#: 回给模型的检索片段总字符上限，超出截断。
RAG_MAX_OUTPUT_CHARS = 6000

#: 百炼 OpenAPI（知识库管理）的 endpoint；检索走 `RAG_BASE_URL_TEMPLATE`，两者不同。
BAILIAN_ENDPOINT = "bailian.cn-beijing.aliyuncs.com"

#: 文档解析器：百炼文档智能，覆盖 PDF / DOCX / 图片等常见格式。
BAILIAN_PARSER = "DASHSCOPE_DOCMIND"

#: 索引固定配置：非结构化文档、数据中心的文件、百炼内置存储。
BAILIAN_INDEX_STRUCTURE_TYPE = "unstructured"
BAILIAN_INDEX_SOURCE_TYPE = "DATA_CENTER_FILE"
BAILIAN_INDEX_SINK_TYPE = "BUILT_IN"

#: 索引任务的轮询间隔与默认超时（建链可能持续数分钟）。
BAILIAN_JOB_POLL_INTERVAL_SECONDS = 5
BAILIAN_JOB_TIMEOUT_SECONDS = 600

#: 上传租约的有效期短，PUT 超时给足余量但不无限等。
BAILIAN_UPLOAD_TIMEOUT_SECONDS = 120

#: 索引任务的终态：成功 / 失败；其余状态视为进行中。
BAILIAN_JOB_DONE_STATUSES = ("COMPLETED", "SUCCESS", "SUCCEED")
BAILIAN_JOB_FAILED_STATUSES = ("FAILED", "ERROR", "CANCELED", "CANCELLED")
