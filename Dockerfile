# syntax=docker/dockerfile:1

# gaca 自身的镜像：CLI 装进来，工作区由 compose 或 `-v` 挂载。
# 与「docker 执行器」（`GAI_EXECUTOR=docker`）是两件事：这里是 gaca 跑在容器里。

# ── 构建层：装依赖、装项目，构建工具不进最终镜像 ──
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# 先只拷贝依赖清单：源码变动时这一层仍命中缓存，不必重装依赖。
COPY pyproject.toml uv.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# ── 运行层：只带 venv 与源码 ──
FROM python:3.13-slim-bookworm AS runtime

# `PYTHONUTF8=1`：容器里没有面向前端的 locale 时，中文读写会落到 ASCII；
# 智能体的文件工具与提示词模板全是 UTF-8，必须显式钉住。
ENV PYTHONUTF8=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

# git：智能体要读历史、看 diff；curl 只用于下面可选的 docker CLI 下载。
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

# 容器内的 gaca 想再用 docker 执行器（Docker-out-of-Docker）才需要 CLI。
# 那要挂宿主 `/var/run/docker.sock`，等于把宿主 root 交给容器，所以不做默认；默认执行器是 host。
ARG WITH_DOCKER_CLI=false
ARG DOCKER_CLI_VERSION=29.10.2
RUN set -eux; \
    if [ "$WITH_DOCKER_CLI" = "true" ]; then \
        case "$(dpkg --print-architecture)" in \
            amd64) docker_arch=x86_64 ;; \
            arm64) docker_arch=aarch64 ;; \
            *) echo "不支持的架构：$(dpkg --print-architecture)" >&2; exit 1 ;; \
        esac; \
        curl -fsSL \
            "https://download.docker.com/linux/static/stable/${docker_arch}/docker-${DOCKER_CLI_VERSION}.tgz" \
            -o /tmp/docker.tgz; \
        tar -xzf /tmp/docker.tgz -C /tmp; \
        install -m 0755 /tmp/docker/docker /usr/local/bin/docker; \
        rm -rf /tmp/docker /tmp/docker.tgz; \
    fi

# 非 root：容器内写文件的归属与宿主机用户分离时，bind mount 的产物仍归宿主用户。
# `.gaca` 必须先建好并归 agent：`gaca-state` 命名卷挂到这里，空卷会继承镜像目录的属主；
# 目录缺失时 Docker 会以 root 创建挂载点，进程写不了。
RUN useradd --create-home --uid 1000 agent \
 && mkdir -p /home/agent/.gaca \
 && chown agent:agent /home/agent/.gaca

COPY --from=builder --chown=agent:agent /app/.venv /app/.venv
COPY --from=builder --chown=agent:agent /app/src /app/src

WORKDIR /workspace
USER agent

# 只以 `gaca` 为入口：镜像里没有常驻服务，也没有要暴露的端口。
ENTRYPOINT ["gaca"]
