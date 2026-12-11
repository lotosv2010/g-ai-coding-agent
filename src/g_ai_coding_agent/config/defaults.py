"""默认值常量：同一个默认值被多处引用时集中放在这里，避免各层各写一份。

只存放纯常量，不 import 任何模块——`config` 位于依赖链最底层，各层都可直接引用。
"""

from __future__ import annotations

__all__ = [
    "DEEPSEEK_BASE_URL",
    "DEFAULT_APPROVAL",
    "DOCKER_IMAGE",
    "EXECUTE_TIMEOUT_SECONDS",
    "LIMA_INSTANCE",
    "LIMA_WORKDIR",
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
