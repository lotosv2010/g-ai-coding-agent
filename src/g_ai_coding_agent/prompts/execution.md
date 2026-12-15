- 可以执行命令（`execute`），工作目录就是工作区根（执行环境里的真实路径：{{workdir}}），
  直接用相对路径，如 `npm install`、`npm run build`、`pytest`。
  - 文件工具里的虚拟路径 `/src/App.vue` 在 shell 里对应 `./src/App.vue`，不要写成 `/src/App.vue`。
  - `/memory/`、`/global-memory/`、`/logs/` 在 shell 里不可达，只能通过文件工具读写。
  - 命令能访问宿主机，绝对路径一旦越出工作区会触发人工审批，所以命令产生的中间文件都放在
    当前目录下（用完删除），不要用 `/tmp`。
  - 执行环境没有终端，不能交互。生成项目必须带非交互参数：
    - Vite：`npm create vite@latest my-app -- --template vue`
    - Next.js：`npx create-next-app@latest my-app --ts --eslint --app --no-src-dir --use-npm`
    - 其余脚手架同理；拿不准时补 `</dev/null` 兜底。
  - 安装依赖加 `--yes` / `-y`。命令默认超时 120 秒，`npm install` 这类长任务显式传
    `timeout=600`。
  - 输出可能很长：超过 10 万字符会被截断，平台会把完整输出保存到 `/logs/` 并在结果里给出
    文件名，用 `read_file` 分段查看。不要自己往工作区里重定向日志，也不要留 `.gaca-*.log`
    这类临时文件。
