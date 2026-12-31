# 音乐入库、YouTube 对话下载与离线播放指南

> Last updated: 2026-12-31
>
> 完整流程覆盖三段：① 两条入库通道（集群内 Telegram `music-bot` 与本机 `sync-music.sh`）从 YouTube 查找/下载原生 M4A；② `ffmpeg`/`flac` 校验 → `beets` 打标签 → 写入 `106:/storage/music` → 触发 Navidrome 扫库；③ iOS / Android 离线缓存客户端设置。
> 服务清单见 [services.md](../reference/services.md)，存储与 `k8s-worker-106` 写权限边界见 [multimedia-repository-nfs-readonly.md](../decisions/multimedia-repository-nfs-readonly.md)。

## 架构与约束（为什么这样设计）

```
路径 A · 集群内（推荐日常使用，绕开办公网证书拦截）
  Telegram 文字 / 语音 ──→ music-bot (homelab k8s-worker-106)
                              ├─ LiteLLM: Qwen3-ASR 语音转写 + 意图解析（网关不可用时自动降级本地规则）
                              ├─ yt-dlp + Deno: 搜索单曲/专辑并下载原生 M4A
                              ├─ beets (beets-library.db 在 local-path PVC，绝不上 NFS)
                              └─ 原子 .part → os.replace 写 /music (media-music-rw, .107 专属 rw NFS)
                                   ──→ Navidrome internal startScan

路径 B · 本机 M5（本地 FLAC/CD 文件或需要本机浏览器 Cookie）
  YouTube / 本地文件 ──→ scripts/sync-music.sh → 校验 + beets → rsync (-rlptvO)
                                   ──→ mr@storage-106:/storage/music → rsync -rcniO 复核 → startScan

Serving 与离线端
  storage-106:/storage/music ──(media-music 只读 NFS)──→ Navidrome (@every 1h + ND_AUTOTRANSCODEDOWNLOAD=true)
                                   ──→ iOS (Amperfy) · Android (Symfonium / subtracks)
```

- ☠️ **只有 `k8s-worker-106`（`192.168.50.107`）对 `/storage/music` 有 NFS `rw` 权限**：Navidrome/Jellyfin/podcast 的容器挂载仍保持 `readOnly: true`，其余 `192.168.50.0/24` 地址仍保持 `ro`（[ADR 2026-12-17 修订](../decisions/multimedia-repository-nfs-readonly.md)）。
- ☠️ **SQLite 绝不上 NFS**：`music-bot` 的 `beets-library.db` 和下载索引 `music-bot.db` 放在 `local-path` PVC `music-bot-data-local`（已进 `worker-backup-script.yaml` 夜备与 H4 白名单），音频先在 Pod `/tmp`（`emptyDir`）下载整理，再以 `.part` → `os.replace` 原子落地到 `/music`。
- ☠️ **NFS 客户端收不到 106 本机写入事件**：Navidrome 的 `ND_SCANNER_WATCHERWAIT=0`（关无效 inotify），靠 `ND_SCANNER_SCHEDULE=@every 1h` 定时扫描，外加 `music-bot` / `sync-music.sh` 写完立即调 Subsonic `startScan`。
- **本机副本策略（D2）**：M5 上**不保留**整套音频副本，只保留 `~/.local/share/music-sync/beets-library.db` 作本机推送索引；推送并过 `rsync -rcniO` 校验后自动清空本地 `staged/`，加 `--cleanup` 时一并清理源目录文件。

## 快速开始

### 0. 集群内 Telegram Bot（`music-bot`，日常语音/聊天入口）

`images/music-bot/` 提供长轮询 Telegram Bot（部署在 `k8s/helm/manifests/media/music-bot.yaml`，构建 workflow 在 `.github/workflows/music-bot-image.yml`）：

- **安全模型**：严格校验 `TELEGRAM_ALLOWED_USER_IDS`（fail-closed，空或非白名单 user ID 一律丢弃），非 root UID/GID `1000` 跑在 `readOnlyRootFilesystem: true`，不暴露 Ingress/HTTPRoute。
- **使用方式**：
  - 直接发文字（如 `帮我下载周杰伦的晴天`、`搜 BigBang MADE 专辑`）或 **Telegram 语音**（经 LiteLLM `mlx-community__Qwen3-ASR-1.7B-8bit` 转写）；
  - 直接贴 YouTube / YouTube Music 链接下载（含 `list=` 时可选单曲或整张歌单，单次歌单上限 25 首）；
  - 搜索走并发 worker 池（`SEARCH_WORKERS`，默认 2），不与下载队列互相阻塞：先回一条进度回执，完成后推送结果（新请求发新消息，回调切换原地编辑）并清理回执；
  - 交互命令：`/search <词>`（含 Topic 纯音频切换）、`/album <词>`、`/lib <词>`（查 Navidrome `search3`）、`/scan`、`/status`。
- **下载报 `HTTP Error 403: Forbidden`**：yt-dlp 解析出的音频流地址绑定发起解析的出口 IP；没有 JS 运行时的话只剩一个免 JS 的 YouTube 客户端可用，地址容易被拒。镜像经 yt-dlp 官方的 `deno` extra 带上 Deno（Debian 的 Node 20 低于 yt-dlp 要求的 22，装了也被判 unsupported，启动日志缺 Deno 会告警）；遇 403 整条命令自动重跑一次（重新解析拿新地址，先删半截 `.part`）。仍失败时查 Loki `{k8s_deployment_name="music-bot"} |= "download failed"`。☠️ 不要把解析和下载拆到不同出口（oracle / 家里），换 IP 取同一个地址必然 403。
- **升级镜像**：改 `images/music-bot/` 推上去 → 等 `.github/workflows/music-bot-image.yml` 产出新镜像 → 把 `sha-*` tag 的 digest 钉进 `k8s/helm/manifests/media/music-bot.yaml` 的 `image`，再推一次由 ArgoCD 同步。
- **换 token / 重建凭据**：token 向 `@BotFather` 要；`litellm_api_key` 留空时 Bot 自动降级为纯规则搜索。`kv put` 会整条覆盖，三个键要一起写；口令走 stdin，不进命令行参数：
  ```bash
  export VAULT_ADDR=https://vault.meirong.dev && just vault login
  read -rs BOT_TOKEN      # 粘贴后回车
  read -rs LITELLM_KEY    # 没有就直接回车
  printf '{"telegram_bot_token":"%s","telegram_allowed_user_ids":"%s","litellm_api_key":"%s"}' \
    "$BOT_TOKEN" "<你的数字 Telegram ID>" "$LITELLM_KEY" | vault kv put secret/homelab/music-bot -
  unset BOT_TOKEN LITELLM_KEY
  ```

### 1. 本机 M5 对话 / 命令行从 YouTube 找歌并入库

在 Antigravity / Claude Code / Qwen Code 中直接用自然语言或语音输入描述想找的歌（如「帮我从 YouTube 找周杰伦的《晴天》并下载」），agent 会通过 `music-ingest` 技能按以下两步走：

```bash
# 第一步：在仓库根搜候选（优先用 "<歌手> <歌名> topic" 避开 MV 对白；默认列前 5 条）
./scripts/sync-music.sh --yt-search "周杰伦 晴天"

# 第二步：确认编号对应的 URL 后下载原生 M4A、写入干净标签、校验、整理并推送到 106
./scripts/sync-music.sh --yt-download "https://www.youtube.com/watch?v=3-DteAHyRnI" \
  --artist "周杰伦" --title "晴天" --album "叶惠美" --year 2003 \
  --push --cleanup -y
```

- 也可以在仓库根用 `just`：`just helm yt-music-search "周杰伦 晴天"`、`just helm yt-music-download "<URL>"`。
- 遇 YouTube 人机校验或区域/登录限制时加 `--cookies-from-browser safari`（或 `chrome`）。
- `--yt-download` 默认只取原生 **M4A (AAC)**（`-f "bestaudio[ext=m4a]/bestaudio"`），不无意义转码成大体积假 FLAC；若未传 `--album`，自动按单曲（`<Artist>/Singles/<Title>.m4a`）入库。

### 2. 本地已下载专辑/单曲入库

把音频放进 `~/Downloads/music/`（整张专辑放独立子目录，散落单曲放顶层即可，脚本会自动区分以免把散落单曲合并成同一张假专辑）：

```bash
# 先检查（完整性 + 去重），不传文件
./scripts/sync-music.sh --check
# 或：just helm sync-music-check

# 确认后打标签、推送到 106、逐个复核校验和、触发 Navidrome 扫描并清理本地文件
./scripts/sync-music.sh --push --cleanup
# 或：just helm sync-music
```

常用运维命令（在仓库根或 `cd k8s/helm` 后执行）：

```bash
just helm music-search "周杰伦"     # 同时查本地 beets 去重库与线上 Navidrome
just helm music-scan                # 立即触发一次 Navidrome Subsonic 扫描
just helm music-status              # 看 homelab 上 Navidrome Pod 与日志
```

## 本机工具链与已知陷阱

M5 工具链声明在 [`macbook/ansible/playbooks/packages.yaml`](../../macbook/ansible/playbooks/packages.yaml) 的 `workstation` 组（只装到 M5，不装到 M3/Studio）：`beets`、`ffmpeg`、`flac`、`rsync`、`yt-dlp`（重跑 `just macbook packages m5` 可补齐）。

| 陷阱 | 为什么会踩 | 脚本怎么避开 |
|---|---|---|
| 系统自带 `/usr/bin/rsync` 是 openrsync | 行为与 3.x 不同，缺新参数 | 脚本显式查找 `/opt/homebrew/bin/rsync`（3.x）并拒绝 openrsync |
| `yt-dlp` 被 Python venv 遮蔽 | `markitdown/.venv/bin/yt-dlp` 排在 PATH 前面、缺 `deno` | 脚本将 `/opt/homebrew/bin` 置顶并优先用 `/opt/homebrew/bin/yt-dlp` |
| macOS APFS 的 NFD 文件名编码 | 带音标字符（如 `Café`）推到 Linux ZFS 会变成组合字符 | 推送与复核统一带 `--iconv=utf-8-mac,utf-8` 转成 NFC |
| macOS 生成 `._*` 与 `.DS_Store` | 传进 `/storage/music` 会让 Navidrome 扫出无效条目 | 全局设 `COPYFILE_DISABLE=1` 且 rsync 排除 `._*` / `.DS_Store` |
| `.cue` 整轨镜像未拆轨 | 整轨单文件在客户端没法单独缓存某一首 | 默认拦截 `.cue` 提示先用 XLD 或 `shnsplit` 拆轨；DSD 可跑 `--transcode-dsd` 转 24-bit FLAC |
| Cloudflare WAF 拦截 Python 默认 UA | `urllib` 默认 UA 打 `music.meirong.dev` 会被 403 挡掉 | Subsonic 请求显式带 `User-Agent: homelab-sync-music/1.0` |
| 凭据进命令行 `argv` | 节点侧 Tetragon 会把 argv 送进 Loki（[安全约定](../reference/tetragon-runtime-detection.md)） | Subsonic 凭据通过 env 进 Python 并算 salted MD5 token，不进命令行参数 |

### Vault 凭据与即时扫描

`--scan`、`--search-library` 的在线查询以及 `--push` 结尾的即时扫描需要 Navidrome 管理员凭据（Vault `secret/homelab/media` 的 `nd_admin_user` / `nd_admin_password`）：

- 本机已有有效 `~/.vault-token`（`just vault login` 有效期 8h）时自动现取；
- 没有 token 时可先运行 `just vault login`，或跳过即时触发（文件已安全落在 106 上，P0 的 `@every 1h` 定时扫描会在一小时内自动入库）。

## 手机离线客户端配置（P3：iOS 与 Android）

### 1. 创建非管理员账号

1. 在电脑浏览器用 Vault 管理员账号登录 `https://music.meirong.dev`（`vault kv get -field=nd_admin_user secret/homelab/media`）。
2. 在 Navidrome 右上角 Settings → Users 新建一个**非管理员**日常账号（如 `matthew`），供手机客户端登录。管理员凭据留在 Vault，不写进手机。

### 2. 客户端选型与离线转码设置

`k8s/helm/manifests/media/navidrome.yaml` 已开启 `ND_AUTOTRANSCODEDOWNLOAD=true`：客户端离线下载未显式指定格式时，服务端自动套用该播放器的转码设定（无损原文件保留在 106 供网页端/桌面端 Feishin 直连，手机只缓存转码版省流量与空间）。

| 平台 | 客户端 | 推荐配置 |
|---|---|---|
| **iOS / iPadOS** | **Amperfy**（App Store，开源 GPLv3） | 服务器 `https://music.meirong.dev`，用非管理员账号登录；Streaming 与 Offline Cache 分别设码率（建议蜂窝 AAC 128–192kbps、离线下载 AAC 192–256kbps，苹果原生容器兼容最好）；支持 CarPlay |
| **Android** | **Symfonium**（主力推荐，Play Store）或 **subtracks**（开源 F-Droid） | 添加 OpenSubsonic / Subsonic 媒体源 `https://music.meirong.dev`；离线缓存建议设 **Opus 160–192kbps**，流播按 Wi-Fi / 蜂窝分开设码率 |
| **桌面端在线** | **Feishin**（开源）或 Navidrome 网页版 | 原音质直播（FLAC / M4A 不转码） |

**验收**：在手机上缓存一张专辑或几首单曲，开启飞行模式，确认封面显示正常且能完整离线播放。

⚠️ **CPU 观察提示（P4）**：`navidrome` 钉在 `k8s-worker-106`（J4105 2c/4G VM，当前 CPU limit 500m）。第一次整张无损 FLAC 专辑转码缓存时，查 homelab Prometheus 的 cAdvisor `container_cpu_cfs_throttled_periods_total`（不要看 `kubectl top`），若节流过高再按实测调 limits。
