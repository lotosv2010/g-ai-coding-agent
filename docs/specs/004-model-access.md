# 004 模型接入

## 目标

`config/` 统一加载配置，`llm/` 按 provider 装配 LangChain 聊天模型（`BaseChatModel`），
上层（`agents/`、`cli/`）只依赖 `llm.build_chat_model()`，不 import 具体供应商包。

## provider 注册表

| provider | 协议 | 端点 | 凭证 |
| --- | --- | --- | --- |
| `deepseek` | OpenAI 兼容 | `GAI_DEEPSEEK_BASE_URL`（默认官方地址） | `GAI_DEEPSEEK_API_KEY` |
| `openai` | OpenAI | 官方默认 | `GAI_OPENAI_API_KEY` |
| `anthropic` | Anthropic Messages | 官方默认 | `GAI_ANTHROPIC_API_KEY` |

### 自定义模型源

除上表内置项外，用户可在配置文件 `providers` 字段（或向导「其他」菜单）声明自定义模型源：

```json
{
  "provider": "dashscope",
  "model": "qwen-max",
  "providers": {
    "dashscope": {
      "protocol": "openai",
      "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
      "api_key": "sk-..."
    }
  }
}
```

- `protocol`：`openai`（走 `ChatOpenAI`，需 `base_url`）或 `anthropic`（走 `ChatAnthropic`，`base_url` 可省，默认官方地址）。
- 名称不能与内置 provider 重名，也不能含 `:`（避免破坏 `provider:model` 解析）。
- `provider:model` 的前缀校验对内置与自定义一视同仁；未知前缀报错时列出全部可用名。
- 环境变量同样可用：`GAI_PROVIDERS` 写单行 JSON。

## 模型选择

- 默认值来自 `GAI_PROVIDER` + `GAI_MODEL`。
- 调用方可用 `provider:model` 覆盖，如 `build_chat_model("deepseek:deepseek-chat")`；只写 `"model"` 则沿用默认 provider。
- 含 `:` 时前缀必须是已注册 provider，否则报错。
- 解析后仍无模型名时，报错并提示设置 `GAI_MODEL`，不内置猜测的模型名。

## 模型别名与切换

两张表写在配置文件（`models` / `role_models` 字段）或环境变量里；环境变量值是单行 JSON
（pydantic-settings 对 `dict` 字段走 `json.loads`）。默认空表，行为与只配
`GAI_PROVIDER` / `GAI_MODEL` 完全一致。

```dotenv
# 别名 → provider:model（或仅 model，则沿用默认 provider）
GAI_MODELS={"flash":"deepseek:deepseek-chat","reasoner":"deepseek:deepseek-reasoner"}

# 角色 → 别名 / provider:model；未配置的角色回落默认模型
GAI_ROLE_MODELS={"planner":"reasoner","coder":"flash"}
```

> 别名值可以是裸模型名（沿用 `GAI_PROVIDER`），也可以写 `provider:model`。

### 解析规则

`resolve_model(name)` 在原有规则上多一步：`name` 先查 `GAI_MODELS`，命中则用别名值继续解析。

- 只展开一层：别名值不再查表，避免别名环与歧义。
- 未知别名原样透传，按「单模型名」处理，不新增报错路径。
- `settings.models` 为空时，与 004 原有行为逐字节一致。

### 按角色取模型

```python
build_chat_model_for_role("coder")   # GAI_ROLE_MODELS 命中则用之，否则用默认
```

角色名由 `agents/` 定义（如 `planner` / `coder` / `reviewer`），本层不校验角色名是否合法。

### 上层如何接

- **CLI**：`gaca --model <别名或 provider:model>` → `build_chat_model(name)`。
- **REPL `/model`**：列表用 `available_models()`（返回别名表副本），切换即重新 `build_chat_model(alias)`。
- **多 Agent**：子 Agent 装配时传自己的角色 → `build_chat_model_for_role(role)`。

CLI 与 `/model` 已随 P3 落地；多 Agent 的角色入口在 P2 落地。

别名表写在 `~/.gaca/config.json` / `.gaca/config.json` 的 `models` 字段（首次向导会写入姓名即别名的列表），
也可用环境变量 `GAI_MODELS` 临时覆盖。

## 错误处理

统一抛 `ProviderConfigError`，消息里点名缺失的环境变量（不含密钥值本身）：

- 未注册 provider；
- provider 对应 API key 为空；
- deepseek 缺少 `GAI_DEEPSEEK_BASE_URL`；
- 无可用模型名。

## 待补充

- 各 provider 的默认 `temperature` / `max_tokens` 策略（当前 anthropic 兜底 `max_tokens=4096`）
- 重试与超时配置
