# Oracle-k3s 节点重建（OCI Free Tier）

> **触发条件**：oracle-k3s 节点（OCI Always Free A1）不可恢复：VM 被终止/重建、
> OS 损坏、boot volume 丢失，或需要从零重做集群。
> **成功判定**：`just argocd-status`（`cd k8s/helm`）**全部** App Synced/Healthy
> （条数对 `ls argocd/applications/*.yaml | wc -l`，**别写死**）；
> `argocd.meirong.dev` 可登录；`just clustermesh-status`（`cd cloud/oracle`）双集群
> connected；夜备恢复后跑一次 `just backup-run` 通过。
> **回滚**：恢复类 runbook 本身即回滚：重建中途失败就回到本流程第 1 步重跑，
> 数据一律从 restic 恢复（见 [backup-recovery.md](backup-recovery.md)），
> 无更早状态可退。注豁免。
>
> Last updated: 2026-12-20
> Status: 生效 SOP

## 现状（一句话）

2026-08-02 之后 oracle-k3s 不再是「轻量采集端」，它承载 **ArgoCD 控制面 + ZITADEL(身份)
+ Loki/Tempo(日志/追踪) + Calibre-Web**。重建的丢数据风险很高：oracle 全部 PVC 都是
`local-path`（无冗余、无 ZFS 快照），唯一安全网是 106 上的 restic 夜备。

## 0. 数据盘点（先做，别跳过）

oracle-k3s 的 local-path PVC（**11 个**，2026-08-20 对着 live 集群重新生成；上一版标题写
"15 个"而正文只列了 12 个，且含已删的 `opencost-pvc`）：

`storage-loki-0` · `storage-tempo-0` · `calibre-books-local` ·
`calibre-web-automated-config-local` · `timeslot-pvc` ·
`trends-data` · `uptime-kuma-data-v2` ·
`readlist-data` · `data-trivy-server-0` · `apps-pg-1` · `zitadel-pg-1`

> `opencost-pvc` 已于 2026-08-19 删除（挂的是 CSV 导出目录，不是 WAL，从来是空的）：
> 见 [records/2026-08-19-opencost-bingen-replay-crashloop.md](../records/2026-08-19-opencost-bingen-replay-crashloop.md)。
> 权威清单是 [reference/storage.md](../reference/storage.md)，核对用
> `kubectl --context oracle-k3s get pvc -A`。

> **两个 CNPG 卷（`apps-pg-1` / `zitadel-pg-1`）的恢复方式不同**：它们由 operator 按
> `Cluster` CR 自动创建，**不要试图把 PVC 内容拷回去**。正确做法是让 ArgoCD 同步出
> `Cluster` 对象（空库自动起来），再把 restic 里的 `miniflux.sql` / `zitadel.sql`
> 用 `psql` 灌进去。核对清单用 `kubectl --context oracle-k3s get pvc -A`。

- 若 **boot volume 保留**（VM 只是 OS 层损坏/重装、或从 OCI 快照恢复）：
  `local-path` 数据在 `/var/lib/rancher/k3s/storage/` 还在 → 不需要恢复，跳过第 7 步。
- 若 **VM 终止重建 / boot volume 删除**：必须先确认 restic 仓库里有最近快照
  （106 上 `RESTIC_PASSWORD=… restic -r /storage/restic snapshots`），然后走
  [backup-recovery.md](backup-recovery.md) 的 restore SOP。
- 对照 [reference/services.md](../reference/services.md) 的服务清单（唯一真相源），逐项确认恢复/重建覆盖。

## 1. 重建 OCI VM（仅 VM 没了才做）

```bash
cd cloud/oracle/terraform
just plan    # 核对实例形状/是否保留 boot volume
just apply
```

- terraform state 在 R2（[terraform-state.md](../reference/terraform-state.md)），换机器也读得到；
  只有 R2 那份也丢了，才需要按 `cloud/oracle/terraform/IMPORT.md` 重新 import。
- 镜像不用找 OCID：按 `variables.tf` 的 `ubuntu_version` 自动取 Canonical 最新的 aarch64 平台镜像，
  `plan` 输出里的 `rebuild_image` 就是新实例会用的那份。这只对新建的实例生效，现有实例不会因为改了版本被替换
  （`source_id` 在 `ignore_changes` 里）。
- 若 VM 还在、只是 OS 层损坏：跳过本步，`cd cloud/oracle/ansible && just cleanup-k3s`
  后直接进第 2 步。

## 2. 节点配置（K3s + firewalld + Gateway API CRD + sysctl）

```bash
cd cloud/oracle
just setup-node          # = cd ansible && just setup-k3s
just fetch-kubeconfig
kubectl --context oracle-k3s get nodes    # 应 Ready
```

`setup-k3s.yaml` 会一并装好：firewalld 放行（K3s/Cilium 端口 + 10.52/10.53 CIDR 信任）、
Gateway API CRD（版本是剧本里的 `gateway_api_version`，与 homelab 同步改）、`fs.inotify.max_user_instances=8192`（当年 falco 因默认 128 被占满而 CrashLoop，其它 inotify 重度 pod 同样需要）、
26.04 起容器需要的 AppArmor 设置（`k8s/ansible/tasks/apparmor-container-compat.yaml`，缺了它容器收不到自己发的信号）。
它还会停用 cloud-init（建 `/etc/cloud/cloud-init.disabled`）并确保 firewalld 在运行：这两者在 Ubuntu 上会构成开机依赖环，
systemd 每次开机随机删掉其中一个（[records/2026-12-04](../records/2026-12-04-oracle-firewalld-boot-ordering-cycle.md)）。
⚠️ 新镜像是否默认启用 firewalld 没核实过。如果首启后 SSH 进不去、或 user_data 没生效，先在串行控制台看
`journalctl -b | grep -i 'ordering cycle'`：首启撞上这个环时，被删的可能是 cloud-init 的网络阶段。
它也在首次启动 k3s **之前**放好 apiserver 的 OIDC 认证、审计日志与 Secret 静态加密（`k8s/ansible/tasks/apiserver-hardening.yaml`，
2026-12-08 起），新节点从第一次启动就加密，不用补 `rotate-keys`。认证的 issuer 是本集群上的 ZITADEL：第 5 步把它恢复之前
OIDC 登录用不了，这段时间用 `just fetch-kubeconfig` 拿到的 admin 证书（apiserver 照常启动，只是 OIDC token 被拒，
ZITADEL 回来后自动恢复，不用重启）。重建完 `just verify-node` 里的「apiserver 加固」一节必须全绿。
⚠️ 不要改 playbook 里 `disable: traefik` 那段：Gateway API CRD 由 playbook 独立安装，
让 traefik 托管会在 k3s 重启时级联删 CRD、路由全断（2026-06-04 踩过）。

## 3. Tailscale

```bash
cd cloud/oracle
just setup-tailscale             # 未入网时 ansible 会打印登录链接，用 meirongdev@ 批准（节点直接是无 tag 的用户设备）；加入 tailnet + 只广播自身 VCN IP /32（10.0.0.26/32，VXLAN 外层目的；Pod CIDR 不广播）
```

验证：homelab 上 `tailscale status` 能看到 `100.107.166.37`。

## 4. Cilium CNI

```bash
cd cloud/oracle
just deploy-cilium
just cilium-status    # Cilium ready
```

## 5. ESO + Vault 信任 + 全量 manifests（bootstrap）

新集群换了 ServiceAccount 签名密钥。ESO 登录 Vault 靠的是 Vault `jwt-oracle/` 挂载里登记的这把公钥
（2026-12-02 起；此前是手工建的 `rss-system/vault-token`），所以 manifests 之前先更新 Vault 侧：

```bash
cd cloud/oracle && just install-eso
just vault oracle-sa-pubkey      # 仓库根：导出新集群的 SA 公钥到 vault/terraform/keys/
just vault plan                  # 期望只有 vault_jwt_auth_backend.oracle 一处 in-place 变更
just vault apply                 # 要 vault-admin 的 token（just vault login）
cd cloud/oracle && just deploy-manifests    # kubectl apply -k manifests/
```

改了公钥要提交 `vault/terraform/keys/oracle-k3s-sa.pub.pem`，否则下一个人 apply 会把它改回旧值。

`deploy-manifests` 会整树 apply（base/gateway/cloudflare-tunnel/vault-store/external-dns +
全部应用 + `argocd/` 的 ns 与 homelab-cluster ESO 凭据）。

- ⚠️ **bootstrap 依赖不入 git**：
  - ZITADEL `login-client` Secret（`zitadel` ns，Login V2 PAT）：从 homelab 备份拷入，
    否则已恢复的 DB 上 setup job 不会重建它。见 `cloud/oracle/manifests/kustomization.yaml`
    头注。

## 6. Cloudflare tunnel

```bash
cd cloud/oracle
just deploy-cloudflare-tunnel    # cloudflare terraform（DNS + 通配路由）+ connector
```

## 7.（仅数据丢失时）从 restic 恢复关键 PVC

按 [backup-recovery.md](backup-recovery.md) 恢复，优先：`storage-loki-0`（日志）、
`storage-tempo-0`（追踪）、`zitadel-pg-1`（身份 DB）、`calibre-books-local`（书库）、
其余 sqlite 卷。

## 8. ArgoCD 控制面重装（重建后 oracle 上还没有 GitOps 控制器）

```bash
cd k8s/helm
just deploy-argocd          # chart + AppProject（只装控制面，不含 Application 注册）
just deploy-argocd-apps     # 注册 argocd/applications/ 下的全部 Application
just argocd-status          # 等全部 Synced/Healthy
```

- 完整 bootstrap 依赖（homelab 侧 `kube-system/argocd-manager` SA/CRB/token → Vault
  `secret/homelab/argocd-homelab-cluster` → ESO `homelab-cluster` Secret）见
  [argocd-control-plane-on-oracle.md](argocd-control-plane-on-oracle.md) 的「bootstrap 依赖」。
- ☠️ destination 语义：`kubernetes.default.svc` = **oracle（控制面所在集群）**；
  homelab 负载必须显式写 `https://100.94.186.7:6443`。写错会把 homelab 全套负载装到 oracle。

## 9. ClusterMesh 重连

```bash
cd cloud/oracle
just connect-clustermesh 100.94.186.7:32379 100.107.166.37:32379
just clustermesh-status
```

（source = homelab，destination = oracle；两个端点参数都要给。重建后状态是 disconnected，
必须重跑。）

## 9b. edge agent `vps-1` 重新加入

重建 node0 后集群换了 CA 和 agent token，vps-1 上原来的 agent 连不上。在 vps-1 上停掉旧的 k3s-agent 并清掉旧状态
（`sudo /usr/local/bin/k3s-agent-uninstall.sh`），确认 ACL 与 DaemonSet 的 edge 排除仍在，再 `just vps-ansible k3s-agent`。

## 10. 验证

1. 服务清单对照 [reference/services.md](../reference/services.md)：`kubectl --context <ctx> get httproute -A`。
2. `argocd.meirong.dev` 等公网入口可登录（Uptime Kuma provisioner 是 PostSync hook，
   ArgoCD 同步时自动重建 monitor）。
3. dead-man's switch：Watchdog → `status.meirong.dev/api/push/…` 链路恢复。
4. 夜备恢复后手动触发一次备份确认仓库健康：
   `kubectl --context oracle-k3s -n backup create job --from=cronjob/restic-backup <name>`。
5. external-dns：域名由 HTTPRoute 声明，无手工 DNS 步骤。
