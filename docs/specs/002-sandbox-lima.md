# 002 沙盒运行时（Lima-VM）

## 目标

用 Lima-VM 提供隔离的 Linux 执行环境，让智能体能在其中安装依赖、运行代码、起容器，并把结果回传。决策见 `docs/decisions/0002-lima-vm-as-sandbox.md`（待补写）。

## 实例生命周期

| 操作 | 命令 |
| --- | --- |
| 创建 / 启动 | `limactl start --name <instance> <template>` |
| 查看 | `limactl list` |
| 停止 | `limactl stop <instance>` |
| 删除 | `limactl delete <instance>` |
| 执行命令 | `limactl shell <instance> -- <cmd>` |

实例名由 `GAI_LIMA_INSTANCE` 指定，模板由可选的 `GAI_LIMA_TEMPLATE` 指定。

## 工具链

实例内需要预装：`docker`、`docker-compose`、`node`、`npm`、`faas-cli`。

## 运行时封装

对外只暴露 `runtime/lima.py`，由它实现 `BaseSandbox`：

- `execute()`：在实例内执行命令，返回退出码与输出。
- `upload_files()` / `download_files()`：在宿主与实例之间传输文件。
- `id`：实例标识。

其余文件操作都由 `execute()` 派生；Agent 代码不得直接 `subprocess` 调 `limactl`。

## 资源限额

- CPU / 内存 / 磁盘通过 Lima 模板配置，默认按本机规格取保守值。
- 单条命令超时由 `GAI_SANDBOX_TIMEOUT_SECONDS` 控制。
- 可写目录限定为 `GAI_SANDBOX_WORKDIR`（默认 `/home/agent/workspace`）。

## 编码

- 调用 `limactl` 时必须显式 `encoding="utf-8"`，否则中文输出会按 GBK 解码出错。
- 命令体用 base64 传输，避免引号与编码损坏。
- Windows 侧加 `CREATE_NO_WINDOW`。

## 验收标准

- 能创建实例并在其中执行 `uname -a`。
- 能上传一个文件、在实例内修改、再下载回宿主持久化。
- 命令超时能中断并返回明确错误。
- 实例外（`workspace/` 以外）写入被拒绝。
