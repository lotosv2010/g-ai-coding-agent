# 003 自研 MCP 服务

## 目标

把沙盒能力、数据库、FaaS、知识库封装成 MCP 服务，供 Agent 通过客户端调用。

## 服务清单

| 服务 | 服务端 | 客户端 | 优先级 |
| --- | --- | --- | --- |
| VM | `servers/vm.py` | `mcps/vm.py` | P0 |
| MySQL | `servers/mysql.py` | `mcps/mysql.py` | P1 |
| FaaS | `servers/faas.py` | `mcps/faas.py` | P2 |
| RAG | `servers/rag.py` | `mcps/rag.py`（只给启动描述，连接走通用 `mcps/client.py`） | 已完成（`docs/specs/013-rag-knowledge-base.md`、`docs/specs/015-rag-mcp-service.md`） |

## 待补充

- 每个服务的工具签名与入参模型
- 鉴权方式
- 部署与端口规划
- 验收标准
