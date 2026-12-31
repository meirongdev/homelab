# Images — 自建容器镜像（Dockerfile 源）

本目录只放 **Dockerfile 在本仓库**的镜像：CI 构建并推送到 `ghcr.io/meirongdev/*`
（各自一个 workflow，按路径触发）。之所以在仓库根而不在 `k8s/` 下：构建与集群解耦
（产物是 ghcr 上的镜像），消费方是各自的清单——清单里 pin 的是 digest，改这里不会
改到任何 Deployment。新自建镜像就在这里加目录 + 加一条 workflow。

⚠️ **`ghcr.io/meirongdev/*` 不等于本目录**：清单里还引用着 `jobs-sg`、`it-tools`、`timeslot`、`trends`、
`readlist`、`exam-website`、`godot-games-web`、`godot-games-nakama-modules`，它们的构建不在本仓库
（这里的 workflow 只构建下表那几个），本仓库只 pin digest 或 tag。
其余服务用的都是上游官方镜像。

☠️ **外部仓库的定时重建会被 GitHub 悄悄停掉**：仓库 60 天没有提交，GitHub 就把它的
`schedule` workflow 置为 `disabled_inactivity`，不发任何通知。`meirongdev/it-tools` 的每周重建
就是这样在 2026-10-05 之后停的，base 修了 CVE 也没人重建，直到 Trivy 报 Stale 才发现。
查状态：`gh workflow list -R meirongdev/<repo> --all`；恢复：`gh workflow enable` 后手动跑一次。

```
images/
├── excalidraw/
│   └── Dockerfile
├── excalidraw-room/
│   └── Dockerfile
├── music-bot/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── music_bot/
│   └── tests/
├── openmaic/
│   └── Dockerfile
└── squoosh/
    ├── Dockerfile
    └── squoosh.conf
```

| 镜像 | 为什么自建 | Workflow |
|------|-----------|----------|
| `excalidraw` | 官方镜像 2026-05 后停更，运行层 brotli Critical 修不掉；只取其静态前端换进新 nginx 壳（同 squoosh） | `.github/workflows/excalidraw-image.yml` |
| `excalidraw-room` | 官方镜像只发 amd64，oracle-k3s 是 arm64 | `.github/workflows/excalidraw-room-image.yml` |
| `music-bot` | Telegram 自然语言/语音选歌下载 + `beets` 整理 + Navidrome 扫库；打包 `yt-dlp` + `ffmpeg` + `flac` + `deno`（yt-dlp 的 JS 运行时，走其 `deno` extra）+ `beets`，强制跑在 `homelab` `k8s-worker-106`（只出 `linux/amd64`） | `.github/workflows/music-bot-image.yml` |
| `openmaic` | 上游 THU-MAIC/OpenMAIC 不发布镜像，`NEXT_PUBLIC_*` 又是构建期参数；按 commit 拉源码构建，运行层加 ffmpeg、删掉用不到的 npm。只出 amd64（只部署在 homelab） | `.github/workflows/openmaic-image.yml` |
| `squoosh` | 上游 `dko0/squoosh` 2022-07 停更，入口是 EOL 的 Node 16 静态服务器且公网可达（15 条 Critical CVE）；只取其静态产物换进新 nginx 壳 | `.github/workflows/squoosh-image.yml` |

> **首次构建后必须手工把 ghcr 包可见性改成 Public**
> （Packages → 包名 → Package settings → Change visibility），
> 否则 oracle 集群拉取需要 imagePullSecret（现有 `meirongdev/*` 镜像均为 public）。
