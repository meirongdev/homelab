# 音乐入库与离线播放：本机整理 → 推到 106 → Navidrome → 离线客户端

> 日期: 2026-12-17
> 状态: 🚧 本机 P1（`sync-music.sh` + 技能 + 指南）、P0（Navidrome 扫描与转码）、`106:/storage/music` worker `rw` export（Ansible 已落地）以及 `music-bot` 镜像/工作流/清单已完成并本地验证；待 `git push` + Vault/GHCR 三步启用及 P3 手机实测
> 结论: 采用「双写入通道 + 统一只读 serving」：本机 `sync-music.sh`（适合本地 FLAC/需浏览器 Cookie）与集群内 `music-bot` Telegram Bot（`images/music-bot/`，钉 `k8s-worker-106` 并走专属 `media-music-rw`），Navidrome（`music.meirong.dev`）仍只读挂载 `media-music`。四段推进：
>       ① ✅ 清单已改（待 push 同步）：Navidrome 开 `@every 1h` + 关 watcher + 开 `ND_AUTOTRANSCODEDOWNLOAD`；
>       ② ✅ 已实施：本机 M5 入库流水线（`scripts/sync-music.sh` + `just helm sync-music*` + `docs/guides/music-ingest.md` + `music-ingest` 技能）；
>       ③ ✅ 架构与代码就绪：修订 [ADR](../decisions/multimedia-repository-nfs-readonly.md) 开放 worker `.107` 对 `/storage/music` 的 `rw`（106 已生效），新增 `media-music-rw`、`images/music-bot/`、`.github/workflows/music-bot-image.yml`、`k8s/helm/manifests/media/music-bot.yaml`（默认 `replicas: 0`）与 `music-bot-data` 备份白名单；
>       ④ 🚧 待激活与手机验收：写 Vault `secret/homelab/music-bot` → push 构建镜像并设 Public → 钉 digest 开 `replicas: 1`；并在 iOS (Amperfy) + Android (Symfonium/subtracks) 做飞行模式缓存验证。
> 关联: [ROADMAP 开放项 #30](../ROADMAP.md) · [媒体只读 NFS 决策](../decisions/multimedia-repository-nfs-readonly.md) ·
>       [存储](../reference/storage.md) · [电子书同步流程](../guides/ebook-sync.md)（P1 照它的形态）

---

## 现状（2026-12-17 实测）

- Navidrome 0.63.2 跑在 `media` ns，钉在 `k8s-worker-106`。音乐目录是 106 上 `/storage/music` 的只读 NFS 挂载
  （PVC `media-music`），DB 在 local-path。服务清单见 [services.md](../reference/services.md)。
- **曲库是空的**：`/storage/music` 下只有空的专辑目录，没有任何音频文件。
- ☠️ **往 106 写进去的歌不会自动入库**，两个原因叠在一起：
  - Navidrome 靠 inotify 监听文件变化，而 inotify 只报经本机文件系统接口发生的改动。歌是在 106 本机
    （NFS 服务端）写的，worker 上的 NFS 客户端收不到事件。
  - 定时扫描默认关（`Scanner.Schedule` 默认 `0`，启动日志 `Periodic scan is DISABLED`），只在启动时扫一次。

  结果是新歌要等 pod 重启，或管理员在网页上手动扫一次。
- 写路径：按 ADR 边界 1，集群对 106 永远只读，写入只走非 k8s 侧。现在没有推送工具，只能手工 ssh。
- 没选定离线客户端。Navidrome 网页版只能在线播放。

## 范围

**目标**：一张专辑从「文件已下载到本机」到「手机离线能播」，一条命令加一次人工确认走完，每一步都有判据。

**不做**：

| 不做 | 为什么 |
|------|--------|
| 针对某个网站的抓取 / 下载器 | ~~不做~~ → **已修订范围（2026-12-17）**：用户需在办公网拦截外另配集群内聊天/语音下载入口；新增自研 `music-bot`（`images/music-bot/`，Telegram Bot + LiteLLM ASR/语义解析 + `yt-dlp` 原生 M4A + `beets`），与本机 `sync-music.sh` 并行，不写具体来源域名或脆弱站外爬虫进 Git |
| Lidarr 这类 *arr 自动获取 | 它围绕 usenet / BT 索引器自动追更，和「按需选歌/专辑」对不上，还要多养额外下载器与索引器 |
| 通用文件管理器或动态 NFS provisioner | 仅对 `k8s-worker-106` 放开 `/storage/music` 静态 `rw` 给 `music-bot`（见 [ADR 2026-12-17 修订](../decisions/multimedia-repository-nfs-readonly.md)）；`Navidrome`/`Jellyfin`/`podcast` 仍保持 `readOnly: true`，不重装 `nfs-client`，SQLite 严禁上 NFS |
| 本机读写挂载 106 的 NFS 来写 | 写路径只走 ssh；106 的 NFS 导出另有收窄计划（ROADMAP #28），不能当写入通道 |
| 音乐改由 Jellyfin + Finamp 承担 | ADR 已定音乐走 Navidrome（元数据与 Subsonic 客户端生态更好） |

## 分阶段实施

### P0 Navidrome 开定时扫描（GitOps 一处改动，先做）

`k8s/helm/manifests/media/navidrome.yaml` 的 env 加两项，并在清单注释里写明原因：

| env | 值 | 为什么 |
|-----|----|--------|
| `ND_SCANNER_SCHEDULE` | `@every 1h` | 增量扫描，开销小。兜底：不管歌用什么方式写进来，最多一小时入库 |
| `ND_SCANNER_WATCHERWAIT` | `0` | 关掉文件监听：它在这个挂载上永远收不到事件，留着只会让人以为「放进去就会自动出现」 |

验收：ArgoCD 同步到新 revision 后，启动日志里不再有 `Periodic scan is DISABLED`；P1 推一张测试专辑，一小时内能在网页上搜到。
⚠️ env 名取自 0.65 的文档，线上是 0.63.2，以这条日志为准。

### P1 本机入库流水线

照 [电子书同步](../guides/ebook-sync.md) 的形态：`scripts/sync-music.sh` 是唯一实现，先 `--check` 只看不传，再 `--push`。
`k8s/helm/justfile`（由根 `justfile` 经 `mod helm` 聚合）已加 `sync-music` / `yt-music-*` 配方，流程写进 [音乐入库指南](../guides/music-ingest.md)，并加了 `.claude/skills/music-ingest/SKILL.md` 技能壳（软链到 `.agents/skills/music-ingest`）。
工具（`flac`、`ffmpeg`、`beets`、`yt-dlp`、`rsync`）已装在 M5 上并纳入 `macbook/ansible/playbooks/packages.yaml` 的 `workstation` 组。

| 步 | 做什么 | 判据 / 坑 |
|----|--------|-----------|
| 1 校验 | FLAC 用 `flac -t`；其他格式用 `ffmpeg -v error -i <文件> -f null -` 完整解码一遍 | 截断的文件按体积看不出来，必须完整解码 |
| 2 预处理 | 整轨 + `.cue` 先拆成分轨（XLD 或 `shnsplit`）；DSD（`.dsf` / `.dff`）先实测 Navidrome 和选定的客户端能不能播，不能就转 FLAC | 拆完回到第 1 步再校验 |
| 3 打标签整理 | beets：MusicBrainz 自动匹配 + fetchart / embedart 内嵌封面，目录 `艺术家/专辑 (年份)/曲号 标题.ext`。匹配不到（华语等发行 MusicBrainz 覆盖较弱）就 as-is 导入保留原标签，或用 Picard 手补 | Navidrome 主要按内嵌标签建库，目录名只给人看。beets 的库（sqlite）放本机，兼做去重索引，前提是所有入库都走这条流水线 |
| 4 推送 | rsync 经 ssh，以 `mr`（媒体目录属主，uid 1000）写进 `/storage/music/<艺术家>/` | 目录 755、文件 644，保持全员可读。用 Homebrew 的 rsync 3.x：系统自带的是 openrsync（兼容 2.6.9） |
| 5 复核 | 同样的源和目标再跑一遍 `rsync -c` 的 dry-run，没有差异才算成功 | 照电子书同步：出错路径（内容不同、远端缺文件）要实测确实报错 |
| 6 入库 | 等 P0 的定时扫描；急的话调 Subsonic `startScan`（要管理员，凭据从 Vault `secret/homelab/media` 现取，curl 用 `--variable` + `--expand-url`，不进 argv） | 判据是 Navidrome 里搜得到这张专辑（Subsonic `search3`），不是文件到了没有 |

脚本写好之前，手工推送一张（在 M5 上跑；`<专辑目录>` 是整理好的专辑那一层）：

```bash
rsync -av --chmod=D755,F644 -e "ssh -i $HOME/.ssh/vgio" \
  "<专辑目录>" mr@100.110.27.111:"/storage/music/<艺术家>/"
```

### P2 推送用专用受限 key（可选优化）

- 推送换成一把专用 key，在 `mr` 的 `authorized_keys` 里用 `command="rrsync /storage/music",restrict` 限定成
  只能 rsync 进音乐目录（rrsync 随 rsync 发行，实施时确认 106 上的路径）。远端路径随之改成相对 `/storage/music` 写。
- ⚠️ `proxmox/ansible/storage-playbook.yaml` 现在用 `copy` 整个覆盖 `mr` 的 `authorized_keys`。加第二把 key 前先改成
  `ansible.posix.authorized_key`，否则下次跑 playbook 新 key 会被冲掉。
- 方向同 ROADMAP #26（平台凭据收口），但这是人用的 key，不并进那条。

### P3 离线客户端

- 在 Navidrome 建一个非管理员账号给客户端用。管理员凭据只留在 Vault，不配进手机。
- 客户端（等 D1）：

  | 平台 | 首选 | 备选 |
  |------|------|------|
  | iPhone / iPad / Mac | Amperfy（开源 GPLv3；离线下载；下载和流播都可转码，Wi-Fi / 蜂窝分别设码率；CarPlay） | — |
  | Android | Symfonium（付费、闭源，社区里最常被推荐） | subtracks（开源，F-Droid；离线下载可设音质） |
  | 桌面在线 | Feishin（开源） | 网页版 |

  按平台筛的完整列表在 [navidrome.org/apps](https://www.navidrome.org/apps/)。
- **手机缓存转码版本**（Opus 或 AAC），原文件留给家里和桌面：Hi-Res FLAC 体积大，而且客户端经
  `music.meirong.dev`（Cloudflare 隧道）访问，在家同步也要出去绕一圈。
- 客户端下载时不能指定格式的，可在服务端开 `ND_AUTOTRANSCODEDOWNLOAD`（下载套用该播放器的转码设置；默认关，给原文件）。
- 验收：手机开飞行模式，已缓存的专辑能完整播放。

### P4 实测与可选项

- **转码 CPU**：worker 是 2c/4G 的 VM，宿主是 J4105，Navidrome 的 limits 本来就小（值见清单）。第一次整张专辑转码下载时
  看 CPU 节流（cAdvisor `container_cpu_cfs_throttled_*`，别看 `kubectl top`），按实测调 requests / limits。
- **备份（D2）**：媒体只有 106 的 raidz1 + sanoid 快照，不进 restic、没有离站副本（ADR 已接受）。花钱买的、难再找到的原件，
  要不要另存一份（本机 / 外置盘），或等 ROADMAP #1 离站备份时单独评估音乐。
- **Navidrome 升级**：线上 0.63.2，上游 2026-11-29 发了 0.65.0。单独一次改动（换 digest、读 release notes），别混进 P0。
- **在家不绕 Cloudflare**：要另做设计（Tailscale 或局域网直达 Gateway），不在本方案内。
- **Finder 拖拽入库（D3）**：要在 106 开 SMB 共享，多一套凭据、多一个服务，默认不做。

## 待定（已拍板部分）

| # | 问题 | 结论 / 影响 |
|---|------|-------------|
| D1 | 手机是 iOS 还是 Android | **已定（2026-12-17）**：iOS（Amperfy）与 Android（Symfonium / subtracks）都要用；已开 `ND_AUTOTRANSCODEDOWNLOAD=true` |
| D2 | 本机要不要留整库副本 | **已定（2026-12-17）**：不留音频副本，仅在本机保留 `beets-library.db` 作去重索引（并可调 Navidrome `search3`），推送复核通过后清理本地暂存 |
| D3 | 要不要 Finder 拖拽入库 | 默认不做 |
| Y1 | YouTube 搜索下载触发入口与格式 | **已定（2026-12-17）**：本机 AI 对话技能（Antigravity / Claude Code / Qwen）；列出候选确认后下载原生 M4A + 嵌入封面再入库 |

## 做完以后

待 `git push` 同步 P0 改动并完成 P0 启动日志验收、推入真实专辑以及 P3 手机飞行模式播放验收后，按 [RULES.md](../RULES.md)：确认 `docs/guides/music-ingest.md` 与 [storage.md](../reference/storage.md) 无漂移，把 ROADMAP #30 关掉并记进 CHANGELOG，删掉本 plan 并更新 [plans 索引](README.md)。
