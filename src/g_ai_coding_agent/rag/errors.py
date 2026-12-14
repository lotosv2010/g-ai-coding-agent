"""知识库检索的错误类型；消息已整理成可直接展示给用户或模型的中文。"""

from __future__ import annotations

__all__ = ["RagConfigError", "RagError"]


class RagError(RuntimeError):
    """检索失败；消息已整理成可直接展示给用户或模型的中文。"""


class RagConfigError(RagError):
    """缺少必要配置，请求尚未发出。"""
