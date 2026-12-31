# Homelab Changelog

> Last updated: 2027-01-01
> 已经做完的事，一条一行，按时间倒着找。**这里只回答「做过什么」**——
> 还剩什么没做看 [ROADMAP.md](ROADMAP.md)，现在是什么样看 [reference/](reference/README.md)。
> 按年滚动：每年 1 月 1 日把上一年的整份挪进 `changelog/YYYY.md`。往年：[2026](changelog/2026.md)。
>
> 展开细节看链接：复盘在 `records/`，取舍在 `decisions/`，现状在 `reference/`，
> 当时的执行过程在 `plans/`。

### 2027

| 时间 | 内容 |
|------|------|
| 2027-01-01 | **`TetragonAppSpawnedShell` 放行容器入口的 shebang 跳转**：12-31 补丁重启后 apps-pg（postgres 镜像入口是 `bash` 形态）与 calibre-web（s6-overlay 用 `bash <脚本>` 拉起服务，一次启动约 22 条）各响一次。父进程、父参数、子参数三者同时匹配才放行，7 天回放只多排除这两个 pod 的启动 ([运行时检测](reference/tetragon-runtime-detection.md)) |
