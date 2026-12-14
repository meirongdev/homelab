# excalidraw — 自建镜像：把官方镜像里已构建好的静态前端换到干净的 nginx 壳里
#
# WHY（2026-12-14）：官方 excalidraw/excalidraw 只有一个 latest tag，2026-05 之后没再推过，
# 运行层是 alpine 3.21 + nginx 1.27.5。Trivy 报 brotli-libs 1.2.0（CVE-2026-111497，Critical，
# 修复 1.2.1），上游不重建就一直挂着。前端是纯静态产物（JS/字体/wasm），Trivy 的发现全在
# 发文件的那层 nginx 里，做法同 images/squoosh：只取 /usr/share/nginx/html 换进 nginx:1.31-alpine。
#
# 实测（2026-12-14）：
#   - 上游镜像与 nginx:1.31-alpine 的 /etc/nginx 逐文件 diff 为空，两边都是 nginx 默认配置，
#     所以只搬页面目录，不需要自带 nginx.conf；
#   - 清单在启动时 sed 改写协作服务器地址再起 nginx（cloud/oracle/manifests/personal-services/
#     excalidraw.yaml 的 command），用到的 sh / find / sed 在 nginx:alpine 里都有，那段 command 不用改；
#   - 本地构建的 amd64、arm64 两份镜像 Trivy Critical 均为 0。
#
# 由 .github/workflows/excalidraw-image.yml 构建多架构（arm64 + amd64）推到
# ghcr.io/meirongdev/excalidraw。base 出 CVE 时 workflow_dispatch 重跑即可：产物层钉的是
# 固定 digest，重建只会换掉 nginx 那层。上游前端更新时，改下面的 digest。

# 产物提取阶段：静态文件与平台无关，用 $BUILDPLATFORM 跑，不走 QEMU。
# excalidraw/excalidraw:latest 的多架构 index digest（2026-05-06 推送，至 2026-12-14 未变）。
FROM --platform=$BUILDPLATFORM excalidraw/excalidraw@sha256:f7ee194addd607bf831d2af0f0a34463dd4225e426cf35199ef0b12a803398e9 AS assets

FROM nginx:1.31-alpine

COPY --from=assets /usr/share/nginx/html /usr/share/nginx/html

EXPOSE 80
