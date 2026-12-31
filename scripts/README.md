# scripts/

> 仓库内全部 CI 检查器与运维脚本索引。设计细节留在对应 `docs/reference/` 或脚本头注释中，本页只作快速定位。

## CI 与本地护栏（`just check` / `just check-render`）

| 脚本 | 用途 |
|---|---|
| [`check-docs.py`](check-docs.py) | 文档组织规则检查器（[R1–R8](../docs/RULES.md)、全仓链接/锚点、`just` 配方、工作区+git 时效、自有技能壳、App 清单与脚本索引对账；`--health` 跑月度体检） |
| [`check-terminology.py`](check-terminology.py) | 术语正典检查 T1–T4（[terminology.md](../docs/reference/terminology.md)）：不存在的 context 名、拼写正典、现状目录单节点误称、`master` 节点误称 |
| [`check-manifests.py`](check-manifests.py) | 清单结构安全 **H1–H6**（Namespace/CRD 独占、App 同集群、ReferenceGrant `v1beta1`、PVC 备份归属、PSA 等级、ESO SA Role；详见 [manifest-safety-checks.md](../docs/reference/manifest-safety-checks.md)） |
| [`check-embedded-scripts.py`](check-embedded-scripts.py) | **E1**：ConfigMap 内嵌脚本与同目录 `.py` 源逐字节一致且 pod 模板带 checksum 注解（`--write` = `just helm gen-embedded-scripts`） |
| [`check-version-pairs.py`](check-version-pairs.py) | 版本与清单配对断言 **V1–V5**（跨 App 同 chart 版本、共享变量组、`cilium`↔`gateway_api`、`versions.just` 防覆盖、`zones.yaml`↔`domainFilters`） |
| [`check-public-ips.py`](check-public-ips.py) | 禁止提交公网 IPv4（白名单 Tailscale/RFC1918/RFC5737/anycast DNS，`public-ip-ok: <理由>` 豁免） |
| [`test-alert-rules.py`](test-alert-rules.py) | PrometheusRule 单元测试（`alert-rule-tests/*.test.yaml` → 钉版本 docker promtool；`just test-alert-rules`） |
| [`render-manifests.py`](render-manifests.py) | 全量渲染 `argocd/applications/*.yaml` 并过 `kubeconform -strict`（`just check-render`，CI `static-checks.yml`） |

## 运维、安全与工具脚本

| 脚本 | 用途 |
|---|---|
| [`tf-r2.sh`](tf-r2.sh) | Terraform R2 state 后端包装（从 Vault 现取凭据再 `exec terraform`；全部 root 的 `just tf` 入口，见 [terraform-state.md](../docs/reference/terraform-state.md)） |
| [`verify-oracle-node.sh`](verify-oracle-node.sh) | oracle-k3s 重启/变更后只读巡检（`just oracle verify-node`；条数动态统计，配套 `just oracle check-node-drift`） |
| [`verify-apiserver-hardening.sh`](verify-apiserver-hardening.sh) | 两集群 apiserver 加固只读巡检（OIDC 认证 / 审计日志 / Secret 静态加密 / 匿名访问关闭） |
| [`kubeconfig-oidc.sh`](kubeconfig-oidc.sh) | 往本机 kubeconfig 增量写入 ZITADEL OIDC 人员登录与 `<cluster>-oidc` context（`just ansible oidc-kubeconfig` / `just oracle oidc-kubeconfig`） |
| [`converge-default-sa.sh`](converge-default-sa.sh) | 将存量 ns 的 `default` ServiceAccount 收敛为 `automountServiceAccountToken: false`（补齐准入策略上线前对象） |
| [`vault-rekey.sh`](vault-rekey.sh) | 轮换 Vault unseal key 并同步更新两处 Secret 与本机文件（`just helm vault-rekey`，仅由人执行） |
| [`hubble-flowlog.py`](hubble-flowlog.py) | 查询 Loki 中 Cilium 流量日志（`edges` / `verdicts`；入口 `just helm netpol-callgraph` / `just helm netpol-verdicts`） |
| [`trivy-cve.py`](trivy-cve.py) | 双集群 Trivy Critical CVE 汇总与重扫（`just helm trivy-critical` / `just helm trivy-rescan`，SOP 见 [trivy-cve-alert-triage.md](../docs/runbooks/trivy-cve-alert-triage.md)） |
| [`sync-ebooks.sh`](sync-ebooks.sh) | 本机电子书 → oracle 的 calibre-web（`--check` / `--upload`；真相源见 [ebook-sync.md](../docs/guides/ebook-sync.md)） |
| [`sync-music.sh`](sync-music.sh) | 本机音乐入库与 YouTube 搜索/下载 → 106 → Navidrome（真相源见 [music-ingest.md](../docs/guides/music-ingest.md)） |
| [`cleanup-duplicates.py`](cleanup-duplicates.py) | 清理 calibre 重复书目：合并同一本书的 EPUB/PDF，经 `calibredb` 删除（`just helm cleanup-calibre-dry-run` 先核对计划） |
