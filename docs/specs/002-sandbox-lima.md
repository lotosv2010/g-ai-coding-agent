# 002 沙盒运行时（Lima-VM）

## 目标

用 Lima-VM 提供隔离的 Linux 执行环境，让智能体能在其中安装依赖、运行代码、起容器，并把结果回传。
选型决策见本规格「运行时封装」一节（不另设 ADR 目录）。

## 实例生命周期

| 操作 | 命令 |
| --- | --- |
| 创建 / 启动 | `limactl start --name <instance> <template>` |
| 查看 | `limactl list` |
| 停止 | `limactl stop <instance>` |
| 删除 | `limactl delete <instance>` |
| 执行命令 | `limactl shell <instance> -- <cmd>` |

实例名由 `GAI_LIMA_INSTANCE` 指定，模板由可选的 `GAI_LIMA_TEMPLATE` 指定。这两个变量目前**无代码消费**，
`Settings` 也尚无对应字段，P4 落地时才接入。

## 工具链

实例内需要预装：`docker`、`docker-compose`、`node`、`npm`、`faas-cli`。

## 运行时封装

对外只暴露 `runtime/lima.py`，Agent 代码不得直接 `subprocess` 调 `limactl`。
`010-command-execution.md` 已落地 `lima` 执行器（`GAI_EXECUTOR=lima`），它复用同样的调用约定，
但只做到"在实例内 `GAI_SANDBOX_WORKDIR` 下跑命令"：

> **限制：首期 lima 执行器不自动同步工作区。** 实例内文件系统与宿主机 `workspace/` 是两套文件，
> 文件工具写的仍是宿主机路径，命令看到的却是实例内路径。`/sandbox` 的 `detail` 会明确提示这一点。
> 上传/下载与双向同步留待本规格后续实现：

- `execute()`：在实例内执行命令，返回退出码与输出。
- `upload_files()` / `download_files()`：在宿主与实例之间传输文件。
- `id`：实例标识。

其余文件操作都由 `execute()` 派生；Agent 代码不得直接 `subprocess` 调 `limactl`。

## 资源限额

- CPU / 内存 / 磁盘通过 Lima 模板配置，默认按本机规格取保守值。
- 单条命令超时由 `GAI_SANDBOX_TIMEOUT_SECONDS` 控制。
- 可写目录限定为 `GAI_SANDBOX_WORKDIR`（默认 `/home/agent/workspace`）。

以上 `GAI_SANDBOX_*` 同样在 P4 落地前无代码消费。

## 编码

- 调用 `limactl` 时必须显式 `encoding="utf-8"`，否则中文输出会按 GBK 解码出错。
- 命令体用 base64 传输，避免引号与编码损坏。
- Windows 侧加 `CREATE_NO_WINDOW`。

## 验收标准

- 能创建实例并在其中执行 `uname -a`。
- 能上传一个文件、在实例内修改、再下载回宿主持久化。
- 命令超时能中断并返回明确错误。
- 实例外（`workspace/` 以外）写入被拒绝。
