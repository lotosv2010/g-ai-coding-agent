# 014 百炼知识库管理（`gaca kb`）

## 目标

把百炼知识库的**写侧生命周期**接进 CLI：上传文档、创建索引、追加文档、查询索引任务、删除文档与索引。

- 只通过 `gaca kb` 命令组暴露，**不向 Agent 暴露**：013 的只读边界不变（`kb_search` / `kb_list`），
  删除、重建这类不可逆动作必须由人显式执行。
- 依赖 `alibabacloud-bailian20231229==1.8.2`（OpenAPI SDK，AccessKey 签名），不手写 HTTP 签名。
- 复用 013 已有的 `rag_access_key_id` / `rag_access_key_secret` / `rag_workspace_id`，
  新增一个字段 `rag_category_id`（文档类目 ID）。

## 接口事实

SDK：`alibabacloud_bailian20231229`，`endpoint = bailian.cn-beijing.aliyuncs.com`，
`Config(access_key_id=…, access_key_secret=…)` 后 `Client(config)`；请求 `auth_type=AK`。

| SDK 方法 | 用途 | 关键入参 | 关键出参 |
| --- | --- | --- | --- |
| `apply_file_upload_lease(category_id, workspace_id, req)` | 申请上传租约 | `file_name` / `md_5`（32 位小写）/ `size_in_bytes`（**字符串**） | `data.file_upload_lease_id`、`data.param.{url, method, headers}` |
| `add_file(workspace_id, req)` | 把已上传对象登记为文档 | `category_id` / `lease_id` / `parser` | `data.file_id` |
| `describe_file(workspace_id, file_id)` | 查文档解析状态 | `file_id` | `data.{file_name, file_type, size_in_bytes, status}` |
| `create_index(workspace_id, req)` | 创建知识库索引 | 必填 `name` / `sink_type` / `source_type` / `structure_type`；可选 `document_ids` / `description` | `data.id`（索引 ID） |
| `submit_index_job(workspace_id, req)` | 对索引全量建链 | `index_id` | `data.{id(任务ID), index_id}` |
| `get_index_job_status(workspace_id, req)` | 查索引任务 | `index_id` / `job_id` / `page_number` / `page_size` | `data.{job_id, status, documents[]}` |
| `list_indices(workspace_id, req)` | 列索引 | `index_name` / `page_number` / `page_size`（**字符串**） | `data.{indices[], total_count, page_number, page_size}` |
| `submit_index_add_documents_job(workspace_id, req)` | 向已有索引追加文档 | `index_id` / `document_ids` / `source_type`（必填） | `data.id`（任务 ID） |
| `delete_index_document(workspace_id, req)` | 从索引删文档 | `index_id` / `document_ids`（必填） | `data.deleted_document[]` |
| `delete_index(workspace_id, req)` | 删整个索引 | `index_id` | `code` / `message`（**无 `data`**） |

固定取值（`config/defaults.py` 常量）：`parser = DASHSCOPE_DOCMIND`、
`structure_type = unstructured`、`source_type = DATA_CENTER_FILE`、`sink_type = BUILT_IN`。

字段命名以生成模型为准，**不按文档示例猜**：

- `get_index_job_status` 的 `pageSize` 在 SDK 里序列化成小写 `pageSize`，而 `list_indices` 是
  `PageSize`——只有用 SDK 才不会踩到；手写 HTTP 必错。
- `AddFileResponseBody.success` 是**字符串**，其余响应是 `bool`；判定失败要兼容两种类型。
- `list_indices` 的分页入参是字符串类型，内部转 `str(...)`。
- `create_index` 的 `document_ids` 为空时**不发该字段**，避免发空数组。

## 决策

| 决策点 | 选择 | 原因 |
| --- | --- | --- |
| 暴露形态 | CLI 命令组 `gaca kb` | 写侧动作不可逆，不进 Agent 工具面；与 `gaca mcp` 同一先例 |
| 认证 | AccessKey（SDK `auth_type=AK`） | 管理接口只认 AK；检索用的 `rag_api_key`（Bearer）不参与 |
| 客户端位置 | `rag/bailian.py` | 与检索客户端（`rag/search.py`）同包，CLI 直接调用；不 import `agents` / `deepagents` / `mcps` |
| SDK 导入 | 方法内部延迟 import | 未用 `gaca kb` 的会话不付 `apscheduler` / `websocket-client` 等传递依赖的 import 成本 |
| 上传实现 | lease → `httpx` PUT 原始字节 → `add_file` | 租约给的 `url` / `method` / `headers` 原样使用，不猜 OSS 参数 |
| 类目 ID | 新字段 `rag_category_id`，可被 `--category` 覆盖 | `apply_file_upload_lease` 与 `add_file` 都强制要求，缺了无法上传 |
| 索引寻址 | `--index` 接受索引 ID 或 `rag_knowledge_bases` 里的别名 | 别名表的值（`pipeline_id`）就是控制台展示的知识库 ID，`gaca kb list` 可核对 |
| 轮询 | `--wait` 才轮询，5s 一次、默认 600s 超时 | 建链可能数分钟；不 `--wait` 时只打印任务 ID，交给 `gaca kb status` |
| 删除 | 默认二次确认，`--yes` 跳过 | 不可逆 |

## 分层

```
config ← rag/bailian.py（config + alibabacloud SDK + httpx + 标准库）
cli/kb.py 只调 rag/bailian.py 的公开函数，不直接碰 SDK
rag/__init__.py 不导出 bailian：Agent 侧（MCP 服务端）拿不到写侧能力
```

`rag/bailian.py` 不 import `deepagents`、`agents`、`mcps`；写侧不进 `servers/rag.py`
（该服务只读，见 `docs/specs/015-rag-mcp-service.md`）。

## 配置

新增 `rag_category_id`，与 013 的 `rag_*` 字段同名字段、同 camelCase 别名：

| 字段 | 类型 / 默认 | 说明 |
| --- | --- | --- |
| `rag_category_id` | `str \| None`（`Settings` 亦为 `None`） | 百炼文档类目 ID；上传文档与登记文档都需要 |

- 配置文件 camelCase：`ragCategoryId`（`config/store.py::_KEY_ALIASES`）。
- `gaca init` 的知识库项在 AccessKey 之后多问一行「文档类目 ID（上传文档用，选填）」。
- `gaca kb upload --category <ID>` 可临时覆盖；两者都没有时报错并给出指引。

## 命令

```
gaca kb list    [--page N] [--size N] [--name 关键字]
gaca kb status  <索引> [任务ID]
gaca kb upload  <文件> [--category ID] [--parser P] [--index 索引] [--wait]
gaca kb create  <名称> [-f 文件ID ...] [-d 说明] [--wait]
gaca kb add     <索引> <文件ID ...> [--wait]
gaca kb rm-doc  <索引> <文件ID ...> [--yes]
gaca kb rm      <索引> [--yes]
```

- `<索引>` 接受索引 ID 或 `rag_knowledge_bases` 的别名。
- `upload` 只做「上传 + 登记」，打印 `file_id`；带 `--index` 时再调
  `submit_index_add_documents_job`，`--wait` 轮询该任务。
- `create` 建空索引；给了 `-f` 就带初始文档。`--wait` 才 `submit_index_job` 并轮询。
- `status` 给了任务 ID 打印任务状态与每篇文档的状态/原因；只给索引时打印索引概览与提示。
- 输出用 rich 表格，列宽自适应；`gaca kb` 无参数时打印整组帮助。

错误映射（`BailianError`，消息可直接展示）：

| 情况 | 消息 |
| --- | --- |
| 缺 AccessKey / 业务空间 | 「知识库管理未配置：缺少 X、Y；在 `gaca init` 里补全或用 `GAI_*` 环境变量。」 |
| 缺类目 ID | 「未配置文档类目 ID：用 `--category` 指定，或在 `gaca init` 里填写 `rag_category_id`。」 |
| 本地文件不存在 | 「文件不存在：…」 |
| `success is False` / `success == "false"` / 非 Success 的 `code` | 「<动作>失败（code）：message」 |
| SDK 抛 Tea 异常 | 「<动作>失败（code，HTTP N）：message」 |
| 上传 PUT 非 2xx | 「上传失败（HTTP N）：…」 |
| 任务 `FAILED` / `ERROR` | 「索引任务 X 失败：文档 a（原因）；…」 |
| 轮询超时 | 「索引任务 X 超时（Ns），当前状态 Y；可用 `gaca kb status` 再查。」 |

## 验收

1. `uv run ruff check src` 干净；`uv run mypy` 无新增错误。
2. 未配置 AccessKey 时 `gaca kb list` 报「知识库管理未配置」并列出缺失字段，不发网络请求。
3. 配好 AK + 业务空间后 `gaca kb list` 打印索引 ID / 名称 / 文档数，ID 与控制台一致。
4. `gaca kb upload 文件 --category default` 依次完成租约、PUT、`add_file`，打印 `file_id`；
   文件不存在或类目缺失时在发请求前就报错。
5. `gaca kb create 名称 -f <file_id> --wait` 打印索引 ID 与任务状态直到 `COMPLETED`。
6. `gaca kb add <索引> <file_id> --wait` 走追加任务并轮询；`gaca kb status <索引> <任务ID>`
   能看到每篇文档的状态。
7. `gaca kb rm-doc` / `gaca kb rm` 无 `--yes` 时要求确认；拒绝时不发任何删除请求。
8. `gaca init` 里能填写并保存 `rag_category_id`，保存后 `gaca kb upload` 不带 `--category` 也能上传。
9. Agent 侧工具列表不受影响：`--trace` 下仍只有 `kb_search` / `kb_list`。

## 相关文件

- `src/g_ai_coding_agent/rag/bailian.py`：SDK 客户端与结果模型
- `src/g_ai_coding_agent/cli/kb.py`：`gaca kb` 命令组
- `src/g_ai_coding_agent/cli/main.py`：注册 `kb_app`
- `src/g_ai_coding_agent/config/{models,settings,store,defaults}.py`：`rag_category_id` 与常量
- `src/g_ai_coding_agent/cli/wizard.py`：`gaca init` 的类目 ID 项
- `docs/specs/013-rag-knowledge-base.md`：只读检索（边界引用本文）
- `docs/pitfalls.md`：SDK 字段大小写与 `success` 类型不一致的坑
