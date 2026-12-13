# syntax=docker/dockerfile:1
# openmaic — 自建镜像（上游 THU-MAIC/OpenMAIC，部署在 homelab，learn.meirong.dev）
#
# WHY：上游不发布镜像（docker-compose.yml 只有 build:），而 NEXT_PUBLIC_* 是**构建期**参数，
# 只能自己构建。由 .github/workflows/openmaic-image.yml 构建并推到 ghcr.io/meirongdev/openmaic。
#
# 与上游 Dockerfile（v1.6.1，与 main 相同）的差异，升级时逐条对照：
#   1. 源码不来自构建上下文，而是按 commit 拉 tarball（OPENMAIC_REF），并按上游 .dockerignore 删掉
#      同样的**根目录**文件（assets、*.md、*.pdf、.env*、openmaic.yml、server-providers*.yml），构建输入与上游一致。
#   2. 运行层加 ffmpeg：本地音视频素材提取要 ffmpeg/ffprobe 在 PATH 上，没有就跳过（再无云端提取器时
#      素材上传直接失败）。我们的 asr 槽位接了网关的 Qwen3-ASR，缺 ffmpeg 等于这条路白接。
#   3. 运行层删掉 npm / corepack / yarn：standalone 的 server.js 用不到它们，而 node 镜像自带的 npm
#      里有 cross-spawn（excalidraw-room 那次是 Critical，见 images/excalidraw-room/Dockerfile）。
#   其余（Node 22、pnpm 10.28.0、构建步骤、uid 1001、/app/data、启动命令）保持上游原样。
#
# 只构建 linux/amd64：只部署在 homelab（arm64 的 oracle 不跑它），QEMU 交叉构建这个 Next.js 应用要慢很多。

# ---- Stage 0: Source ----
FROM alpine:3.22 AS src
# THU-MAIC/OpenMAIC v1.6.1（2026-12-04）。bump 时同步改 workflow 里的版本 tag。
ARG OPENMAIC_REF=0ec55e460d43a5d01d46735962ba140c31c108e2
WORKDIR /src
# ☠️ 只删**根目录**下的：.dockerignore 里不带 `**/` 的模式（`*.md`、`assets`…）只匹配上下文根。
#    2026-12-13 首版用 find 递归删了全部 *.md，把 lib/prompts/、lib/pbl/v2/prompts/、skills/ 下的
#    提示词模板一起删了，镜像照样构建、启动、过探针，第一次生成课程才报「Prompt template not found」。
RUN apk add --no-cache curl && \
    curl -fsSL "https://codeload.github.com/THU-MAIC/OpenMAIC/tar.gz/${OPENMAIC_REF}" \
      | tar xz --strip-components=1 && \
    rm -rf assets openmaic.yml && \
    find . -maxdepth 1 -type f \( -name '*.md' -o -name '*.pdf' -o -name 'server-providers*.yml' \
              -o \( -name '.env*' ! -name '.env.example' \) \) -delete && \
    test -n "$(find lib/prompts -name '*.md' | head -1)"

# ---- Stage 1: Base ----
FROM node:22-alpine AS base
RUN apk add --no-cache libc6-compat && \
    corepack enable && \
    corepack prepare pnpm@10.28.0 --activate
WORKDIR /app

# ---- Stage 2: Dependencies ----
FROM base AS deps
# Native build tools for sharp, @napi-rs/canvas
RUN apk add --no-cache python3 build-base g++ cairo-dev pango-dev jpeg-dev giflib-dev librsvg-dev
COPY --from=src /src/package.json /src/pnpm-lock.yaml /src/pnpm-workspace.yaml ./
COPY --from=src /src/packages/ ./packages/
COPY --from=src /src/scripts/ ./scripts/
RUN --mount=type=cache,id=pnpm-store,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile --ignore-scripts

# ---- Stage 3: Builder ----
FROM base AS builder
# 构建期开关：全部留空 = 上游默认。要开哪个功能就在 workflow 的 build-args 里传，不在这里写死。
ARG ALLOWED_FRAME_ANCESTORS
ARG INTERACTIVE_ASSET_BASE_URL
ARG NEXT_PUBLIC_MAIC_EDITOR_ENABLED
ARG NEXT_PUBLIC_PI_CHAT_ENABLED
ARG NEXT_PUBLIC_COURSEWARE_REFERENCE_ENABLED
ARG NEXT_PUBLIC_SHOW_VOCATIONAL_TEST_UI
ARG NEXT_PUBLIC_ENABLE_VIDEO_EXPORT
ARG NEXT_PUBLIC_VIDEO_EXPORT_CTA_DESTINATION
ARG NEXT_PUBLIC_ENABLE_PPTX_IMPORT
ARG NEXT_PUBLIC_WORKBENCH_ENABLED
ARG NEXT_PUBLIC_PRO_WORKBENCH_ENABLED
ENV ALLOWED_FRAME_ANCESTORS=$ALLOWED_FRAME_ANCESTORS \
    INTERACTIVE_ASSET_BASE_URL=$INTERACTIVE_ASSET_BASE_URL \
    NEXT_PUBLIC_MAIC_EDITOR_ENABLED=$NEXT_PUBLIC_MAIC_EDITOR_ENABLED \
    NEXT_PUBLIC_COURSEWARE_REFERENCE_ENABLED=$NEXT_PUBLIC_COURSEWARE_REFERENCE_ENABLED \
    NEXT_PUBLIC_SHOW_VOCATIONAL_TEST_UI=$NEXT_PUBLIC_SHOW_VOCATIONAL_TEST_UI \
    NEXT_PUBLIC_ENABLE_VIDEO_EXPORT=$NEXT_PUBLIC_ENABLE_VIDEO_EXPORT \
    NEXT_PUBLIC_VIDEO_EXPORT_CTA_DESTINATION=$NEXT_PUBLIC_VIDEO_EXPORT_CTA_DESTINATION \
    NEXT_PUBLIC_ENABLE_PPTX_IMPORT=$NEXT_PUBLIC_ENABLE_PPTX_IMPORT \
    NEXT_PUBLIC_WORKBENCH_ENABLED=$NEXT_PUBLIC_WORKBENCH_ENABLED \
    NEXT_PUBLIC_PRO_WORKBENCH_ENABLED=$NEXT_PUBLIC_PRO_WORKBENCH_ENABLED
COPY --from=deps /app/node_modules ./node_modules
COPY --from=deps /app/packages ./packages
COPY --from=src /src/ ./
# 上游注释：显式的 V8 old-space 让这一步在 1 GiB 容器限制下也能完成（只限 JS 堆）。
RUN NODE_OPTIONS=--max-old-space-size=1024 pnpm run build:packages
RUN pnpm build

# ---- Stage 4: Runner ----
FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    HOSTNAME=0.0.0.0 \
    PORT=3000
RUN apk add --no-cache libc6-compat cairo pango jpeg giflib librsvg ffmpeg && \
    rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
           /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
           /opt/yarn-* /usr/local/bin/yarn /usr/local/bin/yarnpkg && \
    addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
# 上游 #1438：先建好 /app/data 并归运行用户，空卷首次挂载才不是 root:root。
RUN mkdir -p /app/data && chown -R nextjs:nodejs /app/data
USER nextjs
EXPOSE 3000
# --experimental-async-context-frame：上游刻意写在命令行上（Node 22 的 AsyncLocalStorage 性能问题），
# 部署的 NODE_OPTIONS 去不掉它。
CMD ["node", "--experimental-async-context-frame", "server.js"]
