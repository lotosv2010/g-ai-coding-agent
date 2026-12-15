# 安装与本机调试

从零把仓库跑起来：开发态安装、全局命令、配置、运行、断点调试与排错。
已知坑的完整清单见 [`docs/pitfalls.md`](pitfalls.md)，本文只保留上手会撞到的部分。

## 1. 前置条件

| 项 | 要求 | 本机实测 |
| --- | --- | --- |
| Python | `>=3.13,<3.15`（见 `pyproject.toml`） | 系统 `python` 是 3.12.10，**不满足** |
| uv | 建议 ≥ 0.10 | 0.10.10 |
| 终端 | PowerShell 7 / Windows PowerShell 5.1 / Git Bash | Windows 10 |

系统 Python 3.12 装不上本项目，**不要执行 `pip install .`**，一律走 uv——uv 会按
`requires-python` 自动取 3.13 创建 `.venv`：

```powershell
uv python list          # 确认有 cpython-3.13.x 可用
uv sync                 # 建 .venv（3.13）并安装包与 dev 依赖
```

## 2. 安装 A：开发态（推荐日常开发）

```powershell
uv sync                  # 建 .venv，editable 安装本包 + dev 依赖（pytest / ruff / mypy / debugpy）
uv run gaca version      # 冒烟：应打印 0.1.0
uv run gaca --help
```

- editable 安装：改 `src/` 下代码**立即生效**，无需重装。
- `uv run` 默认先同步依赖；不想每次同步用 `uv run --no-sync ...`。
- `pyproject.toml` 的 dev 组变了（例如这次新增 `debugpy`）必须 `uv sync` 才会进
  `uv.lock` 并装进 `.venv`；只改 `pyproject.toml` 不跑 sync，`uv.lock` 里看不到新包。

## 3. 安装 B：全局命令（日常使用）

```powershell
uv tool install -e .          # 装到 uv 的 tool 目录，PATH 里直接有 gaca
gaca version
uv tool list                  # 查看已安装工具（包名 g-ai-coding-agent，可执行文件 gaca）
uv tool uninstall g-ai-coding-agent
```

- `-e/--editable` 与开发态共享同一份 `src/`，改代码即时生效。
- 但工具环境是**独立**的：**依赖变更后需要重装**（`uv tool install -e . --force`）。
- editable 记录的是源码绝对路径，仓库换目录后必须重装。

## 4. 配置

首次 `gaca`（或 `gaca init`）进入配置向导，结果写入 `~/.gaca/config.json`；
`gaca init --reset` 忽略已有配置从零重配。

优先级（高 → 低）：

1. 初始化实参
2. `GAI_*` 环境变量
3. 项目级 `<项目根>/.gaca/config.json`
4. 用户级 `~/.gaca/config.json`
5. 代码默认值

要点：

- **`.env` 不会被读取**。`Settings` 没有配置 `env_file`（见 `config/settings.py`）。
  配置写进 `.gaca/config.json`，或设系统环境变量，或临时
  `uv run --env-file .env gaca`（变量名形如 `GAI_PROVIDER` / `GAI_MODEL` /
  `GAI_DEEPSEEK_API_KEY`）。
- 自定义模型源（`provider` 不在 `openai` / `deepseek` / `anthropic` 内）的凭证只从
  `providers.<name>.api_key` 读，**不会**映射成 `GAI_<NAME>_API_KEY`，环境变量覆盖对它无效。
- 调试模式（`debug`，默认关闭）可用 `GAI_DEBUG=true` 或配置文件里的 `"debug": true` 打开；
  它让 langgraph 把每步原始 updates/values 直接打到 stdout，日常保持关闭。项目级只想对当前项目
  开启时，写 `<项目根>/.gaca/config.json` 即可。
- Windows 上 `0600` 只影响只读位，权限保护实际只在 POSIX 生效；无论哪端都**不要提交**
  `~/.gaca/config.json` 与项目级 `.gaca/config.json`（均含明文 API Key，已在 `.gitignore`）。
- 自查：

  ```powershell
  uv run python -c "from g_ai_coding_agent.config import is_configured; print(is_configured())"
  ```

## 5. 运行

```powershell
uv run gaca                       # 启动即开新会话；接回历史用 /resume
uv run gaca --model <别名>         # 别名（GAI_MODELS）、裸模型名或 provider:model
uv run gaca --trace               # 逐步打印工具调用与结果
uv run gaca -w D:\path\to\project # 把该目录本身作为工作区
```

运行产物位置（见 `config/layout.py`）：

| 内容 | 位置 |
| --- | --- |
| 工作区（智能体唯一可写目录） | 缺省为启动目录本身；`GAI_WORKSPACE_DIR` 可指定子目录，`-w DIR` 时就是 `DIR` |
| 会话库（checkpoint + 会话元数据） | `~/.gaca/projects/<项目 key>/sessions.db` |
| 项目记忆 | `~/.gaca/projects/<项目 key>/memory/` |
| 全局记忆 | `~/.gaca/memory/`（`SOUL.md` 只读、`USER.md` 可写） |

项目 key 由项目根绝对路径清洗而来，例如 `D:\github\g-ai-coding-agent` →
`D--github-g-ai-coding-agent`。工作区里的产物与 `~/.gaca/` 里的会话、记忆互不影响；要清历史就删
状态目录。

会话内命令：输入 `/` 弹出命令菜单；`/model`（方向键选择或 `/model <名称>` 直接切换）、`/new`、`/resume`、
`/memory`、`/skills [reload]`、`/exec`、`/mcp`、`/rag`、`/help`、`/exit`。等待模型或执行工具时终端有 spinner 提示。

### 命令执行器

`GAI_EXECUTOR` 取 `auto`（默认，解析成 `host`）/ `host` / `docker` / `off`。
`/exec` 查看当前档位与审批模式；`GAI_EXECUTOR=off` 时 `execute` 工具不出现在工具列表里（不是调用报错）。

```powershell
$env:GAI_EXECUTOR = "docker"; uv run gaca     # 命令跑进一次性容器
$env:GAI_EXECUTOR = "off";    uv run gaca     # 只读写文件
```

### 容器运行

```powershell
docker build -t gaca:dev .
docker compose run --rm gaca                  # 交互式 REPL，工作区挂宿主当前目录
docker compose run --rm gaca --version
$env:WORKSPACE = "D:\path\to\project"; docker compose run --rm gaca
```

容器内默认 `GAI_EXECUTOR=host`；要用 docker 执行器（DooD，需挂宿主 `docker.sock`）走
`docker compose run --rm gaca-docker-exec`。会话库与记忆存在命名卷 `gaca-state` 里，不随容器销毁丢失。

## 6. 断点调试

### VS Code（已就绪）

仓库自带 [`.vscode/launch.json`](../.vscode/launch.json)，打开仓库后按 F5 选择：

| 配置 | 用途 |
| --- | --- |
| `gaca REPL（调试）` | 默认启动，开新会话 |
| `gaca REPL（调试 + trace）` | 带 `--trace` |
| `gaca REPL（指定模型）` | `--model deepseek-flash`；模型名仅为示例，可改成你配置里的任意别名 |
| `gaca 附加到 5678` | attach 到已运行的 debugpy 监听端口 |

- 在 `cli/repl.py` 的 `run_repl` 或 `agents/assembly.py` 打断点，输入一句话即命中。
- `"console": "integratedTerminal"` 是必需的：REPL 读 stdin，用内部 `debugConsole` 会卡死。
- 想跟进 deepagents / langgraph 内部调用，把 `justMyCode` 改为 `false`。
- 依赖 `src/g_ai_coding_agent/__main__.py`（`python -m g_ai_coding_agent` 等价于 `gaca`）。

### 任意 IDE / 纯命令行

先起调试服务（会挂起等你附加）：

```powershell
uv run python -m debugpy --listen 5678 --wait-for-client -m g_ai_coding_agent
```

JetBrains 用「Python Remote Debug」连 `127.0.0.1:5678`；VS Code 选「gaca 附加到 5678」。
debugpy 已在 dev 依赖组里，`uv sync` 后可用；未 sync 时用 `uv run --with debugpy ...` 临时装。

纯命令行：在可疑位置临时加 `breakpoint()`（Python 3.13 默认进 pdb），或

```powershell
uv run python -c "import pdb,sys; sys.argv=['gaca']; from g_ai_coding_agent.cli.main import app; pdb.runcall(app)"
```

（`python -m pdb -m <包>` 不适用本项目入口。）

### 不打断点也能看过程

- `--trace`：项目自研渲染（`cli/trace.py`，前缀 `AGENT【调用工具】` / `AGENT【工具结果】` /
  `AGENT【工具错误】`），**与 LangSmith 无关**，不需要 `LANGCHAIN_*` 环境变量。
- `/resume`、`/memory`、`/model` 在 REPL 里直接看状态。
- 直接查库：`sqlite3 ~/.gaca/projects/<key>/sessions.db`（Windows 上路径按实际用户名展开）。

## 7. 排错速查

| 现象 | 原因 / 处理 |
| --- | --- |
| `requires-python` 不满足、装不上 | 系统 python 是 3.12；用 `uv sync`，别 `pip install` |
| 中文乱码（脚本/管道抓输出） | Windows 控制台 GBK；`chcp 65001` 或 `$env:PYTHONUTF8=1`；VS Code 用集成终端 |
| 向导卡住 / API Key 输入无响应 | `getpass` 在重定向 stdin 时阻塞；换真实终端 |
| 方向键选不了、只能敲编号 | 非 TTY 时的降级行为，正常 |
| 改了 `.env` 不生效 | Settings 不读 `.env`，见第 4 节 |
| `uv run gaca` 触发权限弹窗 | `.claude/settings.json` 白名单只覆盖 sync/pytest/ruff/mypy；按提示放行 |
| `uv run pytest -q` 报 no tests ran | `tests/` 目前只有空 `conftest.py`，属现状 |
| `uv run mypy` 有既有报错 | `cli/select.py` 的 termios 属性、`cli/wizard.py` 赋值类型，非本次引入 |
| F5 启动后终端无提示符 | `console` 不是 `integratedTerminal`，或没起 `.venv`（先 `uv sync`） |

## 8. 提交前自检

```powershell
uv run ruff check src tests
uv run pytest -q
```

`make lint` / `make test` 等价；`pwsh -File scripts/dev.ps1` 一次跑完 sync + 检查 + 测试。
