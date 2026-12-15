# Skills

本目录是 **Claude Code 的协作资产**，描述怎么在这个仓库里干活。

产品运行时的技能不在这里，而在：

- `src/g_ai_coding_agent/skills/<name>/SKILL.md`：随包分发的内置技能
- `~/.gaca/skills/<name>/SKILL.md`：用户自己的技能
- `<项目根>/.gaca/skills/<name>/SKILL.md`：跟随仓库分发的项目技能

两者的格式相同（YAML frontmatter 的 `name` / `description` + Markdown 正文），但加载机制不同：
后者由 deepagents 的 `SkillsMiddleware` 在每次会话的 `before_agent` 扫描，与这里无关。

规划中的协作技能：

- `mcp-authoring`：写一个自研 MCP 服务的标准流程
- `agent-assembly`：用 `create_deep_agent` 装配智能体的固定套路
