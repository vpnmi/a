停止采集功能说明
================

已改动的文件（若你本地已同步）：
- index.mjs：syncAbortRequested、POST /api/sync/stop、crawlAll 传入 shouldAbort、sync_log.status 为 stopped
- admin.html：红色「停止采集」按钮

必须改动（否则点停止无效）：
- crawler.mjs：crawlAll 增加 options.shouldAbort，策略循环与翻页循环内检测并 break

若 crawler.mjs 无法自动保存（EPERM / 被占用）：
1. 先关闭正在运行的 node index.mjs（Ctrl+C）
2. 在项目根执行：  node wb/apply_seerfar_crawler_stop.mjs
3. 若仍失败，关闭 Cursor/杀毒对 crawler.mjs 的占用后再执行，或把 wb/apply_seerfar_crawler_stop.mjs 里的三处替换手工粘贴进 crawler.mjs

重启 node index.mjs 后，管理页点「停止采集」即可；正在翻页/等待网络时最多延迟约数十秒才会停。
