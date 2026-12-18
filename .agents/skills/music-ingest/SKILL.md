---
name: music-ingest
description: Search and download music from YouTube via natural language/chat, or ingest local audio files into Navidrome (music.meirong.dev) via storage-106. Use when the user asks to find/download a song or album from YouTube ("从 YouTube 找歌", "帮我下载这首歌", "我想听...", "下载音乐", "把本地音乐同步到 Navidrome", "music-ingest", "sync-music").
argument-hint: "[song/artist query or local path]"
allowed-tools: Read, Bash(./scripts/sync-music.sh *), Bash(just helm *)
---

# Music Ingest & YouTube Download → Navidrome

**本文是技能入口壳，不是流程真相源。改流程请改 [docs/guides/music-ingest.md](../../../docs/guides/music-ingest.md)，不要改本文件。**
本机唯一实现：`scripts/sync-music.sh`（日常聊天也可用集群内 Telegram `music-bot`，见指南）。

## 快速工作流

1. **先查再确认**：`./scripts/sync-music.sh --yt-search "<歌手> <歌名>"`（纯音频优先加 `topic`）；查曲库用 `--search-library "<词>"`。列前 3–5 条请用户确认后再下。
2. **下载并入库**：`./scripts/sync-music.sh --yt-download "<URL>" --artist "<歌手>" --title "<歌名>" [--album "<专辑>" --year "<年份>"] --push --cleanup -y`（仅本机下载则去掉 `--push --cleanup`；遇风控加 `--cookies-from-browser safari`）。
3. **本机音频入库**：先 `./scripts/sync-music.sh --check`，确认后再 `--push --cleanup`。

## 必须守住的约束

- ☠️ **写权限边界**：本机路径只经 `scripts/sync-music.sh` 通过 SSH 推 `106:/storage/music`；集群内仅 `k8s-worker-106` 的 `music-bot` 挂载 `media-music-rw`，Navidrome/Jellyfin 始终只读（[ADR](../../../docs/decisions/multimedia-repository-nfs-readonly.md)）。
- ☠️ **凭据不进 argv**：Subsonic 扫描凭据由脚本经 Vault/环境变量内部读取，不拼进命令参数或 URL。
- ⚠️ **无活跃 Vault token 时**：文件已校验落盘 106，告知用户可等 Navidrome `@every 1h` 定时扫描，或跑 `just vault login` 后执行 `./scripts/sync-music.sh --scan`。
