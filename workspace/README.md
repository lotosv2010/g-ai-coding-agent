# workspace

智能体默认可写的根目录。产生的代码、日志、构建产物都落在这里。

- 本目录下的内容不入库（仅 `README.md`）。
- 系统状态不在这里：会话库在 `~/.gaca/projects/<项目 key>/sessions.db`，
  长期记忆分全局 `~/.gaca/memory/` 与项目 `~/.gaca/projects/<项目 key>/memory/`，
  见 `docs/specs/008-memory.md` 与 `docs/specs/009-directory-layout.md`。
- 工作区可换成任意目录：`gaca -w <目录>` 时该目录本身就是工作区，不再追加 `workspace/`。
- 不要在这里放置任何凭据。
- 清理方式：保留 `README.md`，删除其余内容——会话与记忆不受影响。
