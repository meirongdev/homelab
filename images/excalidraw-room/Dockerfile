# excalidraw-room — 自建多架构镜像
#
# WHY: 官方 excalidraw/excalidraw-room 只发 amd64,oracle-k3s 是 arm64。upstream 本身
# 是纯 Node/Socket.IO(无原生依赖),用 buildx 多架构重构即可。由
# .github/workflows/excalidraw-room-image.yml 构建并推到 ghcr.io/meirongdev/excalidraw-room。
#
# 源码按 commit pin(见 ROOM_REF),tarball 拉取,确定性构建。upstream 已多年稳定。
# 2026-12-07 20 → 24(Active LTS):Node 20 已 EOL,且 node:20/22-alpine 自带 npm 里的 cross-spawn
# 7.0.x 带 CVE-2026-137199(Critical);node:24-alpine 实测为 0。
ARG NODE_VERSION=24-alpine

FROM node:${NODE_VERSION} AS builder
# excalidraw/excalidraw-room @ master (2023-12-15) — bump 时同步改 workflow 的 tag。
ARG ROOM_REF=03ff435860b508d7cd9e005cfc90f7977ae2a593
WORKDIR /build
RUN apk add --no-cache curl
RUN curl -fsSL "https://codeload.github.com/excalidraw/excalidraw-room/tar.gz/${ROOM_REF}" \
      | tar xz --strip-components=1
RUN yarn install --frozen-lockfile
RUN yarn build
# 剪掉 dev 依赖,给运行时留精简 node_modules。
# ⚠️ upstream 把 eslint / cross-env / ts-node-dev / typescript 等开发工具写在 dependencies 里,
# --production 剪不掉,它们又带进 cross-spawn 7.0.3(CVE-2026-137199)。dist/index.js 运行时只
# require express / socket.io / debug / dotenv,所以先 yarn remove 这些工具(连孤儿依赖一起清、
# 同步改 lockfile),再按改过的 lockfile 装生产依赖。
RUN yarn remove --silent eslint cross-env ts-node-dev typescript prettier \
      @typescript-eslint/eslint-plugin @typescript-eslint/parser eslint-config-prettier \
      eslint-plugin-prettier @excalidraw/eslint-config @excalidraw/prettier-config \
      @types/debug @types/express @types/node \
 && yarn install --frozen-lockfile --production && yarn cache clean

FROM node:${NODE_VERSION} AS runtime
ENV NODE_ENV=production \
    PORT=80
WORKDIR /excalidraw-room
COPY --from=builder /build/package.json /build/yarn.lock ./
COPY --from=builder /build/node_modules ./node_modules
COPY --from=builder /build/dist ./dist
EXPOSE 80
USER node
# upstream package.json: "start" = "node dist/index.js";根路径返回 "... is up :)"
CMD ["node", "dist/index.js"]
