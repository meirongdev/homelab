---
name: music-ingest
description: Search and download music from YouTube via natural language/chat, or ingest local audio files into Navidrome (music.meirong.dev) via storage-106. Use when the user asks to find/download a song or album from YouTube ("从 YouTube 找歌", "帮我下载这首歌", "我想听...", "下载音乐", "把本地音乐同步到 Navidrome", "music-ingest", "sync-music").
argument-hint: "[song/artist query or local path]"
allowed-tools: Read, Bash(./scripts/sync-music.sh *), Bash(just helm *)
---

# Music Ingest & YouTube Download → Navidrome

**改流程请改 [docs/guides/music-ingest.md](../../../docs/guides/music-ingest.md)，不要改本文件。**
本文只作 agent 技能入口壳；唯一实现是 **`scripts/sync-music.sh`**。

## 对话找歌与入库工作流（自然语言 / 语音输入）

1. **先查再问，别盲下**：当用户用自然语言说想找/下载某首歌或专辑时，先运行：
   ```bash
   ./scripts/sync-music.sh --yt-search "<歌手> <歌名>"
   ```
   - 搜纯音频可优先搜 `"<歌手> <歌名> topic"`，列出前 3–5 条候选（编号、时长、频道、标题、URL），向用户确认选哪一条（防止下到带长片头对白的 MV、翻唱或 1 小时循环版），除非用户明确要求自动选第一条。
   - 若用户问曲库里是否已有，可先跑 `./scripts/sync-music.sh --search-library "<关键词>"`。
2. **确认后下载并入库**：用户选定候选后，从视频标题提取**干净的** `--artist`、`--title`（若是专辑曲目/有明确专辑年份可加 `--album`、`--year`，不要把 YouTube 频道名如 `GM Lyric` 写进歌手标签），一条命令完成下载原生 M4A + 嵌入封面 + 完整性校验 + `beets` 整理去重 + `rsync` 推 106 + checksum 复核 + 触发 Navidrome 扫描 + 清理暂存：
   ```bash
   ./scripts/sync-music.sh --yt-download "<URL>" \
     --artist "<歌手>" --title "<歌名>" \
     [--album "<专辑>" --year "<年份>"] \
     --push --cleanup -y
   ```
   - 如果用户只要求下载到本机而不推 106，去掉 `--push --cleanup`。
   - 若遇 YouTube 风控/登录验证报错，提示重试时加上 `--cookies-from-browser safari`（或 `chrome`）。
3. **本机已下载音乐入库**：先 `./scripts/sync-music.sh --check` 检查完整性（`flac -t` / `ffmpeg`）、`.cue`/DSD 与 `beets` 去重，向用户确认后再 `./scripts/sync-music.sh --push --cleanup`。

## 必须守住的约束

- ☠️ **k8s 对 106 永远只读**：绝不尝试从集群 Pod 写 `/storage/music`；写路径只走 `scripts/sync-music.sh` 经 SSH `mr@100.110.27.111` 推送。
- ☠️ **凭据不进命令行 argv**：Navidrome Subsonic 扫描由脚本内部通过 Vault/环境变量读入，不要把密码或 token 拼进 shell 参数或 `curl` URL。
- ⚠️ 若无活跃 Vault token 无法当场触发 `startScan`，告知用户文件已校验落盘 106，Navidrome 的 P0 每小时定时扫描（`@every 1h`）会自动入库（或请用户先跑 `just vault login` 后执行 `./scripts/sync-music.sh --scan`）。
