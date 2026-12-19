# syntax=docker/dockerfile:1
# music-bot — Telegram 自然语言/语音选歌下载 + beets 整理 + Navidrome 触发入库（仅 linux/amd64，部署在 homelab k8s-worker-106）
#
# WHY：
#   - 打包 yt-dlp + ffmpeg + flac + deno + beets 为单一容器；
#   - deno 是 yt-dlp 解 YouTube 签名/n 参数 challenge 的 JS 运行时（yt-dlp-ejs 的执行端），走 yt-dlp 官方的
#     `deno` extra 由 pip 装进来。不用 apt 的 nodejs：trixie 只有 Node 20，yt-dlp 要求 Node ≥ 22，
#     装了也被判 unsupported，等于没有 JS 运行时，只剩一个免 JS 的客户端可用，下载时间歇性 403；
#   - 构建时跑一次 `deno --version`：二进制坏了（架构/glibc 不对）在 CI 就失败，不留到线上静默降级；
#   - 构建由 .github/workflows/music-bot-image.yml 触发，推到 ghcr.io/meirongdev/music-bot；
#   - 容器只跑 UID/GID 1000（匹配 storage-106 NFS all_squash anonuid=1000/anongid=1000），
#     配合 readOnlyRootFilesystem: true，运行时写操作只落在 /tmp（emptyDir）、/data（local-path PVC）和 /music（worker rw NFS）。

FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp/music-bot/home \
    XDG_CONFIG_HOME=/tmp/music-bot/xdg-config \
    XDG_CACHE_HOME=/tmp/music-bot/xdg-cache \
    BEETSDIR=/tmp/music-bot/beets

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      ca-certificates \
      ffmpeg \
      flac && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && \
    deno --version

COPY music_bot ./music_bot

RUN groupadd --gid 1000 music && \
    useradd --uid 1000 --gid 1000 --home-dir /tmp/music-bot/home --shell /usr/sbin/nologin music && \
    mkdir -p /data /music && \
    chown -R 1000:1000 /app /data /music

USER 1000:1000

EXPOSE 8080

CMD ["python3", "-m", "music_bot"]
