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
> Last updated: 2026-12-29
> Status: 生效 SOP

## 这个集群上有什么

ArgoCD 控制面、ZITADEL（全站 SSO）、LiteLLM 网关（虚拟 key 只存在它的库里）、Loki/Tempo、Calibre-Web 等公网服务，以及 DGX 的备用出口
`oracle-jp`。全部 PVC 都是 `local-path`（无冗余、无 ZFS 快照），唯一安全网是 106 上的 restic 夜备。

⚠️ 整套流程没有演练过：命令按仓库现状逐条核对过，但没有从头跑过一遍。

## 0. 数据盘点（先做，别跳过）

oracle-k3s 的 local-path PVC（以 `kubectl --context oracle-k3s get pvc -A` 与 [storage.md](../reference/storage.md) 为准）：

`storage-loki-0` · `storage-tempo-0` · `calibre-books-local` ·
`calibre-web-automated-config-local` · `timeslot-pvc` ·
`trends-data` · `uptime-kuma-data-v2` ·
`readlist-data` · `data-trivy-server-0` · `apps-pg-1` · `zitadel-pg-1`

- **boot volume 与 k3s 状态都在**（例如从 OCI 快照恢复、实例换壳）：`/var/lib/rancher/k3s/` 里的集群状态和 `local-path` 数据是一体的，
  不需要恢复，跳过第 8 步。
- ☠️ **要重装 k3s**：`just cleanup-k3s` 跑的是 `k3s-uninstall.sh`，会删掉整个 `/var/lib/rancher/k3s`，**local-path 数据一起没**。
  先把 `/var/lib/rancher/k3s/storage/` 拷到别处；新集群会给每个 PVC 建新目录，旧数据要自己搬进去，按「数据丢失」处理。
- **VM 终止重建 / boot volume 删除**：先确认 restic 仓库里有最近的快照（在 106 上以 root 跑 `restic -r /storage/restic snapshots`，
  口令别写进命令行），再往下做。
- 对照 [reference/services.md](../reference/services.md) 的服务清单（唯一真相源），逐项确认恢复/重建覆盖。

## 1. 重建 OCI VM（仅 VM 没了才做）

```bash
cd cloud/oracle/terraform
just plan    # 核对实例形状/是否保留 boot volume
just apply
```

☠️ 新 VM 会换掉三个地址，它们写死在多处，开工前先列出来，拿到新值后一起改：

| 地址 | 现值 | 怎么找 |
|---|---|---|
| Tailscale IP | `100.107.166.37` | `git grep -n '100\.107\.166\.37'`（ACL、两份 Cilium values、homelab 的监控与 OTel、vps-1 的 agent 等），另有各台机器的 kubeconfig。能保留节点状态就保留（见第 3 步） |
| VCN 私网 IP | `10.0.0.26` | `git grep -n '10\.0\.0\.26'`（Terraform 没固定它；`egress-proxy` 的 `hostIP`、ACL、网络策略、Cilium values） |
| 公网 IP | 不入库 | 两台 DGX 的 `oracle-jp` 的 `server` 字段（[egress-proxy.md §2](../reference/egress-proxy.md#2-dgx-本机客户端)） |

- terraform state 在 R2（[terraform-state.md](../reference/terraform-state.md)），换机器也读得到；
  只有 R2 那份也丢了，才需要按 `cloud/oracle/terraform/IMPORT.md` 重新 import。
- 镜像不用找 OCID：按 `variables.tf` 的 `ubuntu_version` 自动取 Canonical 最新的 aarch64 平台镜像，
  `plan` 输出里的 `rebuild_image` 就是新实例会用的那份。这只对新建的实例生效，现有实例不会因为改了版本被替换
  （`source_id` 在 `ignore_changes` 里）。
- 若 VM 还在、只是要重装 k3s：跳过本步，先按第 0 步保住数据，再 `cd cloud/oracle/ansible && just cleanup-k3s`，
  然后进第 2 步。

## 2. 节点配置（K3s + firewalld + Gateway API CRD + sysctl）

```bash
cd cloud/oracle
just setup-node          # = cd ansible && just setup-k3s
just fetch-kubeconfig
kubectl --context oracle-k3s get nodes    # 能列出节点即可；NotReady 属正常，CNI 在第 4 步才装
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

验证：homelab 上 `tailscale status` 能看到这台节点。旧 VM 的磁盘还读得到时，先把 `/var/lib/tailscale/tailscaled.state` 拷过来再启动
tailscaled，可以沿用原来的 Tailscale IP（没实测过）；否则按新 IP 改第 1 步列出的各处，先改 ACL 并 apply。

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

`deploy-manifests` 只 apply 根树：全部 Namespace、网关、cloudflared、ClusterSecretStore、external-dns 的密钥、`databases/`，以及 `argocd/`
的 ns 与 ESO 凭据。各应用是独立 App，要等第 7 步 ArgoCD 起来才部署。此时 CNPG 的 CRD 还不存在，`databases/` 里的 `Cluster` /
`Database` 会报 `no matches for kind`，属预期，第 7 步同步时补上。

- ⚠️ **bootstrap 依赖不入 git**：
  - ZITADEL `login-client` Secret（`zitadel` ns，Login V2 PAT）：从 homelab 备份拷入，
    否则已恢复的 DB 上 setup job 不会重建它。见 `cloud/oracle/manifests/kustomization.yaml`
    头注。

## 6. Cloudflare tunnel

```bash
cd cloud/oracle
just deploy-cloudflare-tunnel    # cloudflare terraform（DNS + 通配路由）+ connector
```

## 7. ArgoCD 控制面重装（重建后 oracle 上还没有 GitOps 控制器）

```bash
cd k8s/helm
just deploy-argocd          # chart + AppProject（只装控制面，不含 Application 注册）
just argocd-status          # 先确认控制面自己正常
```

- 完整 bootstrap 依赖（homelab 侧 `argocd-manager` 身份 → Vault 现签 token → ESO `homelab-cluster` Secret）见
  [argocd-control-plane-on-oracle.md](argocd-control-plane-on-oracle.md) 的「bootstrap 依赖」。
- 登录只有 ZITADEL SSO，此时它还没起来：break-glass 命令在 `k8s/helm/values/argocd.yaml` 的 `admin.enabled` 注释里。
- ☠️ destination 语义：`kubernetes.default.svc` = **oracle（控制面所在集群）**；
  homelab 负载必须显式写 `https://100.94.186.7:6443`。写错会把 homelab 全套负载装到 oracle。

**数据没丢**：直接注册全部 App，跳到第 9 步。

```bash
just deploy-argocd-apps     # 注册 argocd/applications/ 下的全部 Application
just argocd-status          # 等全部 Synced/Healthy
```

**数据丢了**：先别注册全部 App，照第 8 步先恢复数据库。☠️ ZITADEL 与 LiteLLM 一启动就会在空库里初始化出一套新的，再灌旧数据就冲突了。

## 8.（仅数据丢失时）从 restic 恢复

取回快照的命令与各类数据的放回方式见 [backup-recovery.md](backup-recovery.md)。

### 8.1 数据库（先于应用）

两个 CNPG 卷由 operator 按 `Cluster` CR 自动创建，**不要把 PVC 内容拷回去**，灌的是夜备里的 `miniflux.sql` / `litellm.sql` / `zitadel.sql`。

1. ⚠️ `cloud/oracle/manifests/databases/apps-pg-cluster.yaml` 的 `bootstrap.initdb.import` 指向早已销毁的 `rss-postgres`，对在用的库没有影响，
   但**全新建库时会去连它，按 CNPG 的语义会卡在导入**（未实测）。先在 Git 里删掉 `import:` 与 `externalClusters:` 两段并推送。
2. 只装 operator 和两个库：
   ```bash
   kubectl --context oracle-k3s apply -f argocd/applications/cnpg-operator.yaml     # 等它 Healthy
   kubectl --context oracle-k3s apply -k cloud/oracle/manifests                     # 补上第 5 步没建出来的 apps-pg
   kubectl --context oracle-k3s apply -f cloud/oracle/manifests/zitadel/zitadel-pg-secrets.yaml -f cloud/oracle/manifests/zitadel/zitadel-pg-cluster.yaml
   kubectl --context oracle-k3s get cluster -A                                      # 都要 Cluster in healthy state
   ```
3. 用实例的超级用户灌 SQL（`exec -i apps-pg-1 -c postgres -- psql -U postgres -d <库>`，zitadel 是 `zitadel-pg-1`），再核对表属主是租户角色，
   不是 `postgres`。
4. `apps-pg` 上由 Vault 用的角色不在任何清单里，要重建。口令只走 stdin，别进 argv：
   ```bash
   PW="$(openssl rand -hex 24)"
   kubectl --context oracle-k3s -n databases exec -i apps-pg-1 -c postgres -- psql -U postgres -v ON_ERROR_STOP=1 <<SQL
   CREATE ROLE vault LOGIN CREATEROLE PASSWORD '${PW}';
   GRANT pg_signal_backend TO vault;
   CREATE ROLE backup_reader NOLOGIN;
   GRANT pg_read_all_data TO backup_reader;
   GRANT CONNECT ON DATABASE miniflux, litellm TO backup_reader;
   GRANT miniflux, litellm, backup_reader TO vault WITH ADMIN TRUE, INHERIT FALSE, SET FALSE;
   SQL
   ```
   再把 `vault/terraform/database.tf` 里 `oracle_apps_pg` 的 `password_wo_version` 加 1，用同一个口令
   `export TF_VAR_oracle_pg_vault_bootstrap_password="$PW"` 后 `just vault plan && just vault apply`，最后立刻
   `vault write -f database/rotate-root/oracle-apps-pg`。这条连接走 ClusterMesh，所以要先做第 9 步。漏掉这步的症状：
   ESO 领不到 miniflux / litellm / 夜备的库凭据。

### 8.2 应用与其余 PVC

```bash
cd k8s/helm && just deploy-argocd-apps && just argocd-status
```

应用起来后 PVC 才会创建。书库、各 sqlite 卷按「经 Git 把副本改成 0 → 替换文件 → 改回」恢复（手工 scale 会被 selfHeal 拉回），
做法见 [跨集群搬家 SOP](stateful-service-cross-cluster-migration.md)。优先级：`calibre-*`、`readlist-data`、`uptime-kuma-data-v2`、
其余 sqlite；哪些卷在备份里以 [storage.md](../reference/storage.md) 为准。

## 9. ClusterMesh 重连

```bash
cd cloud/oracle
just connect-clustermesh 100.94.186.7:32379 100.107.166.37:32379   # source = homelab，destination = oracle；oracle 换了 IP 就用新的
just clustermesh-status
```

重建后必须重跑，否则 homelab 的应用连不上 LiteLLM，Vault 也连不上 `apps-pg`。

## 9b. edge agent `vps-1` 重新加入

重建 node0 后集群换了 CA 和 agent token，vps-1 上原来的 agent 连不上（DGX 的主出口 `vps1-us` 跑在宿主 systemd 里，不受影响）。在 vps-1 上停掉旧的 k3s-agent 并清掉旧状态
（`sudo /usr/local/bin/k3s-agent-uninstall.sh`），确认 ACL 与 DaemonSet 的 edge 排除仍在，再 `just vps-ansible k3s-agent`。

## 10. 验证

1. 服务清单对照 [reference/services.md](../reference/services.md)：`kubectl --context <ctx> get httproute -A`。
2. `argocd.meirong.dev` 等公网入口可登录（Uptime Kuma provisioner 是 PostSync hook，
   ArgoCD 同步时自动重建 monitor）。
3. dead-man's switch：Watchdog → `status.meirong.dev/api/push/…` 链路恢复。
4. 夜备恢复后手动触发一次备份确认仓库健康：
   `kubectl --context oracle-k3s -n backup create job --from=cronjob/restic-backup <name>`。
5. external-dns：域名由 HTTPRoute 声明，无手工 DNS 步骤。
