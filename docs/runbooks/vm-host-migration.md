# Homelab VM 跨宿主机迁移

> Last updated: 2026-12-31
> Status: SOP（还没执行过，按需取用）
>
> **触发条件**：需要将 homelab 的控制面 VM（`k8s-node`）或 worker VM（`k8s-worker-106` / PVE VM 名 `k3s-exp`）迁移到其他物理宿主机，或通过新增节点渐进迁走负载。
> **成功判定**：目标宿主承载对应节点并稳定运行，集群两节点 `Ready`、全量 Pod 就绪，且跨集群链路（ArgoCD / ClusterMesh / OTel / Vault / restic / vzdump）与 `just ansible verify-node`（涉及控制面时）验收通过。
> **回滚**：路线一保留旧宿主关机状态下的原 VM 磁盘至新机验收完毕（回退只需关新开旧）；路线二走对应重建与备份恢复（[homelab-rebuild.md](homelab-rebuild.md) / [backup-recovery.md](backup-recovery.md)）。

## 1. 迁前盘点与硬约束

两台 VM 分别跑在不同的独立 Proxmox VE 宿主上，配置真值在 [`proxmox/terraform`](../../proxmox/terraform/variables.tf) 与 [`proxmox/terraform-storage`](../../proxmox/terraform-storage/variables.tf)，PVC 清单见 [reference/storage.md](../reference/storage.md)。

| 节点 | VMID / PVE 名 | 当前宿主 | 规格与磁盘 | 网络与关键依赖 |
|---|---|---|---|---|
| `k8s-node`（控制面） | `100` / `k8s-node` | `pve`（`192.168.50.4`，5600H 笔记本） | 10c / 13312MiB / 120G `local-lvm`（13 个 `local-path` PVC） | 挂在 `pve` 的 NAT 子网 `10.10.10.10/24`，TS `100.94.186.7`（用户设备、无 tag）；承载 k3s server、Vault、Prometheus/Grafana、`cloudflared` |
| `k8s-worker-106`（worker） | `200` / `k3s-exp` | `storage-106`（`192.168.50.106`，NAS） | 2c / 4096MiB / 30G `local-lvm`（4 个 `local-path` PVC） | 直挂 LAN `192.168.50.107/24`，TS `100.74.162.97`；十余个服务与扫描 Job 硬钉该节点名，且 `106:/storage/music` 仅对 `.107` 开放 `rw` |

动手前必须确认的 4 条硬约束：

1. **目标机必须是 `x86_64`**：homelab 负载包含大量仅支持 `linux/amd64` 的镜像（[tech-stack.md](../reference/tech-stack.md)），不能直接平移到 Apple Silicon Mac 等 ARM64 机器。
2. **保住 `k8s-node` 的 Tailscale IP（`100.94.186.7`）与「无 tag」身份**：
   - oracle-k3s 侧指向 homelab 的全部 ArgoCD Application、ESO 访问 Vault（`:31952`）、OTel remote-write & KRR（`:31090`）、Loki Alertmanager（`:31093`）与 ClusterMesh（`:32379`）全硬编码了 `100.94.186.7`。
   - 共享进来的两台 DGX Spark 只对**个人用户设备**（无 tag）可见，对 `tagged` 设备完全不可见（[tailscale-network.md](../reference/tailscale-network.md)），而 homelab 的 Prometheus 要从 `k8s-node` 抓它们的推理与主机指标。若为 `k8s-node` 重注册 Tailscale，**不要**导出带 tag 的 `TS_AUTHKEY`（直接走交互登录即可，见 [tailscale-network.md](../reference/tailscale-network.md)）。
3. **`k8s-node` 的 `10.10.10.0/24` NAT 子网去留**：搬离旧 `pve` 时，需先决定是在新宿主复刻 `10.10.10.1/24` NAT（改动最小），还是借机将其直接迁入 LAN `192.168.50.0/24`（即落实 [ROADMAP #17](../ROADMAP.md#开放项)）。
4. **`k8s-worker-106` 离开 `storage-106` 后的 NFS 源 IP 陷阱**：家用路由器（`192.168.50.1`）会把经它转发的局域网连接 MASQUERADE 成 `.1`（[storage.md](../reference/storage.md)）。目前 worker 挂在 `106` 本机网桥不经过路由器；搬到新物理机后，若新宿主与 `106` 不在同一台二层交换机上、`music-bot` 写 `106:/storage/music` 会因源 IP 变成 `.1` 而失去 `rw` 权限。

## 2. 迁移路线选型

| 路线 | 适用场景 | 优点 | 代价 |
|---|---|---|---|
| **一、`vzdump` + `qmrestore` 原盘平移** | 目标机也是 x86_64 Proxmox VE | 保留全部 `local-path` PVC、K3s 证书与 `tailscaled.state`（TS IP 不变），停机窗口短 | 旧系统包与配置一并带走；需同步更新 Terraform state |
| **二、干净重建 + `restic` / `rsync` 恢复** | 目标机不是 PVE（纯 KVM / 裸机 Ubuntu），或想彻底重装系统 | 复用现有 [homelab-rebuild.md](homelab-rebuild.md) 与 [backup-recovery.md](backup-recovery.md)，顺便清理历史包袱 | 控制面停机时间较长；重注册 Tailscale 需防 IP/tag 漂移 |
| **三、新增 worker 渐进迁负载** | 只是给笔记本 `pve` 或 `storage-106` 减负，不急着动控制面 | 单服务级停机（秒~分钟级），风险最低 | 不消除控制面仍在旧机的问题；需给新节点补备份白名单与监控 |

> ⚠️ 两台旧 PVE 均为**独立单节点**（未建 Corosync 集群，见 [proxmox-host-upgrade.md](proxmox-host-upgrade.md)），不能使用 PVE UI 在线 Migrate。

---

## 3. 路线一：目标机为 Proxmox VE（`vzdump` + `qmrestore`）

### 3.1 新宿主前置配置

1. 新 PVE 装好 Debian/Proxmox、`vmbr0`（直通 `192.168.50.0/24` LAN）与 `local-lvm`（或等价 thin-pool 存储），确保工作机 `~/.ssh/vgio` 可免密登录新 PVE `root`。
2. **决定控制面网段处理方式**（仅搬 `k8s-node` 时需要）：
   - **选项 A（沿用 `10.10.10.0/24`，改动最小）**：在新 PVE 的 `vmbr0` 上配置第二个地址 `10.10.10.1/24`、`net.ipv4.ip_forward=1` 与对 `10.10.10.0/24` 的出站 `MASQUERADE`；同时在新 PVE 安装 Tailscale，开启 IP 转发并通告 `10.10.10.0/24`（可选同时通告 `192.168.50.0/24`），在 Tailscale 控制台批准后关闭旧 `pve` 的子网通告。把 `k8s-worker-106` 上的静态路由（[setup-k3s-worker.yaml](../../k8s/ansible/playbooks/setup-k3s-worker.yaml)）的 `via 192.168.50.4` 改成新 PVE 的 LAN IP。
   - **选项 B（顺便把 `k8s-node` 迁入 LAN `192.168.50.x`，ROADMAP #17）**：需要按 §3.4 同步改 K3s/Cilium/DNS 配置，切换期需修改多处代码并重启服务。

### 3.2 旧宿主停机冷备

为保证盘上 Vault raft、Postgres、sqlite 与 containerd 状态完全一致，跨宿主迁移使用停机冷备（`--mode stop`）：

```bash
# 若搬的是 worker (k8s-worker-106)：先在工作机排空节点
kubectl --context k3s-homelab cordon k8s-worker-106
kubectl --context k3s-homelab drain k8s-worker-106 --ignore-daemonsets --delete-emptydir-data --timeout=300s

# 在旧宿主（pve 为 192.168.50.4 + VM 100；storage-106 为 192.168.50.106 + VM 200）执行：
qm shutdown <vmid> --timeout 180
qm set <vmid> --onboot 0   # 防止旧宿主意外重启后把原 VM 拉起，造成双活冲突

# 打停机冷备（目标目录可复用 106 NFS / 本地临时盘；需确保空间足够）
vzdump <vmid> --dumpdir <目标目录> --mode stop --compress zstd
```

> ⚠️ `k8s-node` 在 `192.168.50.4` 停机后，Vault 与 homelab 控制面离线，后续若要跑 `just proxmox ...` 需先按 [terraform-state.md](../reference/terraform-state.md) 取 R2 break-glass 环境变量。

### 3.3 新宿主恢复与开机

把 `.vma.zst` 传输到新 PVE 后执行恢复：

```bash
# 在新 PVE 宿主执行
qmrestore <路径>/vzdump-qemu-<vmid>-*.vma.zst <vmid> --storage local-lvm

# 核对并按新硬件调整配置（保持 balloon=0，防止 kubelet 静默超卖）
qm config <vmid>
qm set <vmid> --onboot 1 --protection 1
# 如新机核数/内存充裕，按需调整：
# qm set <vmid> --cores <N> --memory <MiB> --balloon 0
```

如果采用 §3.1 选项 B（把 `k8s-node` 迁入 LAN），此时**不要直接拉起 K3s 对外服务**或先在隔离/单机状态改完 §3.4 的网络配置。注意：`k8s-node` 已置入 `/etc/cloud/cloud-init.disabled`（[setup-k3s.yaml](../../k8s/ansible/playbooks/setup-k3s.yaml)），改 IP 须登录 VM 直接改 `/etc/netplan/`，PVE 层的 cloud-init 设置不会生效。

确认无误后启动：

```bash
qm start <vmid>
```

### 3.4 选做：将 `k8s-node` 迁入 LAN `192.168.50.0/24`（仅执行 ROADMAP #17 时）

若选择放弃 `10.10.10.0/24`，至少需同步修改以下位置（建议先在仓库立 ADR 后实施）：

1. **VM 内网络与 DNS**：将 `k8s-node` 的 `/etc/netplan/` 改为 `192.168.50.x/24`（网关 `192.168.50.1`）；若直连 LAN 后公网 53 可达，修改 [node-dns.yaml](../../k8s/ansible/tasks/node-dns.yaml) 与 `/etc/rancher/k3s/resolv.conf` 指向 `1.1.1.1` / `8.8.8.8`（不再绑 `10.10.10.10:53` stub）。
2. **K3s 与 Cilium**：更新 `/etc/rancher/k3s/config.yaml` 与 [setup-k3s.yaml](../../k8s/ansible/playbooks/setup-k3s.yaml) 中的 `tls-san`；更新 [k8s/cilium/values.yaml](../../k8s/cilium/values.yaml) 的 `k8sServiceHost` 并重跑 `cd k8s/helm && just deploy-cilium`（跑完必跑 `just connect-clustermesh`）。
3. **Worker 连接**：更新 [setup-k3s-worker.yaml](../../k8s/ansible/playbooks/setup-k3s-worker.yaml) 中 `K3S_URL` 与 worker 节点上的 `/etc/systemd/system/k3s-agent.service.env`，并移除不再需要的 `/etc/netplan/60-k3s-controlplane-route.yaml` 及 [setup-tailscale.yaml](../../k8s/ansible/playbooks/setup-tailscale.yaml) 中的 `5240` ip rule 断言。
4. **Tailscale 子网**：新 PVE 通告 `192.168.50.0/24` 供 `oracle-k3s` 经 underlay 访问；☠️ `k8s-node` **依然不能通告自己的 LAN `/32`**，否则与另一台通告 `192.168.50.0/24` 的 subnet router 产生路由投毒。

### 3.5 同步仓库 IaC、Ansible 与监控

1. **Terraform state 对齐**（避免下次 `apply` 触发 `-/+` 重建删除磁盘）：
   - 更新对应 root（控制面改 [`proxmox/terraform`](../../proxmox/terraform/variables.tf)，worker 改 [`proxmox/terraform-storage`](../../proxmox/terraform-storage/variables.tf)）的 `proxmox_node`、`proxmox_node_ssh_address`、`proxmox_endpoint` / `_tunnel` 目标 IP、以及 `vm_cores` / `vm_memory` 默认值。
   - 先确认 `justfile` 中的 `_tunnel` 已指向新 PVE 地址并开启隧道（`just tf` 本身不自动起隧道，需先 `just _tunnel`），再执行 `just tf state rm` 与 `just tf import` 对齐状态：

     ```bash
     # 以控制面 root 为例（worker root 为 proxmox/terraform-storage，资源名 proxmox_virtual_environment_vm.k3s_exp，VMID 200）
     cd proxmox/terraform
     just _tunnel
     just tf state rm proxmox_virtual_environment_vm.k8s
     just tf import -var proxmox_endpoint=https://127.0.0.1:18007 \
       proxmox_virtual_environment_vm.k8s <新node_name>/100
     just plan   # 必须确认无 `-/+` replace
     ```

2. **Ansible 与宿主监控**：
   - 更新 [`proxmox/ansible/inventory.yaml`](../../proxmox/ansible/inventory.yaml) 与 [`k8s/ansible/inventory/hosts.yaml`](../../k8s/ansible/inventory/hosts.yaml)（`proxmox_host` 及 `k8s-node` 的 `ProxyCommand`）。
   - 在新 PVE 宿主执行宿主机基线：

     ```bash
     cd proxmox/ansible
     just sshd-harden
     just node-exporter
     just host-security
     # 若迁了 worker 且仍需要周备：配置新 PVE 的 vzdump 作业到 106 NFS（或改写 vzdump-worker-vm.yaml 目标）
     ```

   - 若旧宿主退役或更换 IP，同步更新 [`k8s/helm/values/kube-prometheus-stack.yaml`](../../k8s/helm/values/kube-prometheus-stack.yaml) 的 `node-exporter-metal-nodes` 抓取列表，以及 [`prometheus-rules.yaml`](../../k8s/helm/manifests/monitoring/alerts/prometheus-rules.yaml) / [`storage-alerts.yaml`](../../k8s/helm/manifests/monitoring/alerts/storage-alerts.yaml) / 对应 Grafana 看板里的宿主地址与名称。

---

## 4. 路线二：不留旧盘 / 非 Proxmox 宿主（重建 + 恢复）

适合目标机是纯 KVM/libvirt、裸机 Ubuntu，或借搬迁彻底重装操作系统。

### 4.1 迁移 `k8s-worker-106`（不影响控制面）

1. 在新机器安装 Ubuntu 26.04（x86_64），配置 LAN IP（如 `192.168.50.107/24`）及到 `10.10.10.0/24` 的路由（若控制面仍在 `10.10.10.10`）。
2. 若沿用节点名 `k8s-worker-106`：先在旧 worker drain 后关机并 `kubectl --context k3s-homelab delete node k8s-worker-106`；若启用新节点名，需同步更新仓库中所有 `nodeSelector`、`backup/overlays/homelab/worker-cronjob.yaml` 与 `PVCOnUnbackedNode` 规则排除项。
3. 在工作机将新节点入网并加入集群：

   ```bash
   cd k8s/ansible
   just setup-tailscale-worker
   just join-worker
   ```

4. 停掉 worker 上的 4 个有状态负载，按 [stateful-service-cross-cluster-migration.md](stateful-service-cross-cluster-migration.md) 的两遍 `rsync` 手法直接拷贝旧节点 `/var/lib/rancher/k3s/storage/` 下的对应 PVC 目录（或从 `106` 的 `restic --host homelab-worker` 快照恢复，见 [backup-recovery.md](backup-recovery.md)）。

### 4.2 迁移 `k8s-node`（控制面整套重建）

1. **前置核查**：
   - 在旧 `k8s-node` 下线前，先把 R2 break-glass 环境变量导出到当前 shell（[homelab-rebuild.md](homelab-rebuild.md) / [terraform-state.md](../reference/terraform-state.md)）。
   - 在 `storage-106` 核对当日 `restic` 快照完整，并用 `restic ls` 确认仅打 warn 不中断夜备的 `multica.dump`、`multica-backend-uploads`、`open-notebook.surql`、`openmaic-data` 与 Garage 快照均在库内（[backup-recovery.md](backup-recovery.md)）。
2. **新机安装底座**（按 [homelab-rebuild.md](homelab-rebuild.md) 流程，其中 Tailscale 入网要特别留意 tag 问题）：
   - ⚠️ 为避免失去对 DGX Spark 的可见性，`k8s-node` 的 Tailscale **不能带 tag**：`just setup-tailscale` 会打印登录链接，用 `meirongdev@` 批准即得到无 tag 的用户设备，批准后到 Tailscale 控制台确认 key 过期已关闭（默认 180 天）。如果拿到了新的 Tailscale IP，必须全局搜索替换仓库里的 `100.94.186.7` 并推送至 `oracle-k3s` 侧 ArgoCD 生效。
   - 执行装机与核心组件部署（ArgoCD 控制面常驻 `oracle-k3s`，无需在 homelab 重装 ArgoCD）：

     ```bash
     cd k8s/ansible
     just setup-tailscale
     just setup-k8s
     just fetch-kubeconfig

     cd ../helm
     just deploy-cilium
     just deploy-gateway-api-crds
     just deploy-vault          # vault-0 要等 vault-auto-unseal Secret 才起得来，见 homelab-rebuild.md Phase 5
     just deploy-eso
     just setup-vault-eso
     ```

3. **恢复状态与重连双集群**：
   - 按 [backup-recovery.md](backup-recovery.md) 恢复 Vault raft snapshot（并用旧 `vault-keys.json` 解封，☠️ 先另存一份，`just vault-init` 会覆盖它；如换了 Vault 根配置还需按 `argocd-control-plane-on-oracle.md` 跑 `just vault apply` 与更新集群 CA 到 `secret/homelab/argocd-homelab-cluster`）、`apps-pg` 各租户库的 dump、SurrealDB export、sqlite（`open-notebook` / `jobs-sg`）、文件目录与 Garage 元数据及数据块。
   - 重建 `oracle-k3s` ArgoCD 纳管 homelab 所需的 bootstrap 身份与凭据（见 [argocd-control-plane-on-oracle.md](argocd-control-plane-on-oracle.md)），然后重连 ClusterMesh 与 worker：

     ```bash
     # 在仓库根：恢复 homelab 的 argocd-manager SA 与新集群 CA
     kubectl --context k3s-homelab apply -f argocd/bootstrap/homelab-argocd-manager.yaml
     # 按 argocd-control-plane-on-oracle.md 写回新集群 caData 到 secret/homelab/argocd-homelab-cluster，
     # 并触发 oracle 侧 ESO 刷新：
     kubectl --context oracle-k3s -n argocd annotate externalsecret homelab-cluster force-sync="$(date +%s)" --overwrite

     cd k8s/helm
     just homelab-recover
     just connect-clustermesh <homelab-ts>:32379 100.107.166.37:32379

     # 控制面是全新集群，必须给 worker 下发新 node-token
     cd ../ansible
     just join-worker
     just verify-node
     ```

> **折中变体（纯 KVM/libvirt 原盘平移）**：若目标机不是 PVE 而是普通 Linux KVM/libvirt，又想保留旧盘，可在旧 PVE 停机后用 `qemu-img convert -O qcow2 /dev/pve/vm-<vmid>-disk-0 <out>.qcow2` 导出磁盘，在目标机用 `virt-install --import` 挂 `virtio-scsi` + `vmbr0` 启动，兼得路线一的免恢复优势与非 PVE 环境兼容性。

---

## 5. 路线三：不搬控制面，新增 worker 渐进迁负载

如果目的只是分担 `pve`（5600H 笔记本）或 `storage-106` 的计算/内存压力：

1. 在新 x86_64 机器装好 Ubuntu 26.04 并加入 Tailscale（参考 [setup-tailscale.yaml](../../k8s/ansible/playbooks/setup-tailscale.yaml) 补全 `5200`/`5240`/`5260` `ip rule` 防护与 `10-no-foreign-sweep.conf`）。
2. 参考 [setup-k3s-worker.yaml](../../k8s/ansible/playbooks/setup-k3s-worker.yaml) 以 `k3s-agent` 加入现有 `homelab` 集群（注意 `k3s_version` 必须与控制面一致）。
3. **补全监控与备份归属**（否则会触发 `PVCOnUnbackedNode` 或静默丢备份）：在 `backup/overlays/homelab` 为新 worker 增加或扩展 `restic` 夜备脚本，并更新 [prometheus-rules.yaml](../../k8s/helm/manifests/monitoring/alerts/prometheus-rules.yaml) 中的节点白名单。
4. 按 [storage.md](../reference/storage.md) 与 [stateful-service-cross-cluster-migration.md](stateful-service-cross-cluster-migration.md) 的流程（停服 → 双遍 `rsync` 数据卷 → 删旧 PVC → 改 `nodeSelector` 在新节点重建）逐个迁出负载。

---

## 6. 迁移后全量验收清单

全部步骤完成后逐项核对，缺一不可：

```bash
# 1) 节点与全集群 Pod（应全为 Ready / Running）
kubectl --context k3s-homelab get nodes -o wide
kubectl --context k3s-homelab get pods -A --no-headers \
  | awk '$4!="Completed" && $4!="Succeeded"{split($3,a,"/"); if(a[1]!=a[2] || $4!="Running") print}'

# 2) 控制面 apiserver 加固（若涉及 k8s-node）
cd k8s/ansible && just verify-node

# 3) Tailscale ip rule 与跨集群联通（在控制面和 worker 节点分别检查）
# 应含 5200 / 5240（若保留 10.10.10.0/24）/ 5260，且不到 table 52 劫持 LAN
ip rule list | grep -E '^52[0-9][0-9]:'

# 4) ClusterMesh 与 oracle 侧 ArgoCD / ESO 状态
cd k8s/helm && just clustermesh-status
kubectl --context oracle-k3s -n argocd get applications
kubectl --context oracle-k3s get externalsecrets -A

# 5) 媒体 NFS 与备份通路
kubectl --context k3s-homelab -n media exec deploy/jellyfin -- ls /media >/dev/null && echo NFS-OK
cd k8s/helm && just backup-run

# 6) 仓库静态检查（更新 inventory / Terraform / 文档后）
cd ../.. && just check
```

若迁过控制面，另需验证 `k8s-node` 还看得见共享的 DGX Spark（在节点上 `curl -sf http://100.97.87.120:8000/metrics >/dev/null && echo OK`，Prometheus 的 `dgx-inference` 抓的就是它）。验收全部稳定后，再回收旧宿主上的停机 VM 与临时快照。
