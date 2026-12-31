# Setup K3s Cluster

homelab 集群的安装与节点管理（Ansible）。集群是**双节点**：
control-plane `k8s-node`（pve 上的 VM）+ worker `k8s-worker-106`（storage-106 上的 VM）。

## Prerequisites

- 控制面节点的 VM 由 [Proxmox VM Setup](../proxmox/README.md) 预配（`proxmox/terraform`）；
  worker 的 VM 由 `proxmox/terraform-storage` 预配。
- Cilium values 在 `cilium/`（**manual-helm，不走 ArgoCD**），应用部署在 `helm/`。

## Functionality

### 装控制面

```bash
cd ansible
just setup-k8s          # 在 LAN 内（经 pve 跳板）
just setup-k8s-remote   # 不在 LAN 时，走 Tailscale
```

出问题就清干净重来：

```bash
just cleanup-k8s
just setup-k8s
```

### 加 worker

```bash
cd ansible
just join-worker        # playbooks/setup-k3s-worker.yaml
```

⚠️ **动 worker 前先读 `playbooks/setup-k3s-worker.yaml` 的文件头约束**：它与控制面
**不在同一网段**（LAN `192.168.50.0/24` vs pve 内的 `10.10.10.0/24`），并且多一条 ip rule。
取舍见 [decisions/storage106-as-homelab-worker.md](../docs/decisions/storage106-as-homelab-worker.md)。

### 其它

```bash
just fetch-kubeconfig   # 取 kubeconfig（context 名 k3s-homelab）
just fix-dns            # 重新下发节点 / pod DNS（tasks/node-dns.yaml）
just update-firewall    # 关掉节点上的 ufw：数据面归 Cilium，主机防火墙会让节点重启后连不上
just verify-node        # 只读巡检：节点重启 / 重建后必跑
just os-patch           # 系统补丁（默认只预检），流程见 docs/runbooks/os-patching.md
just os-release-upgrade <节点>   # Ubuntu 发行版升级，见 docs/runbooks/os-release-upgrade.md
just host-security      # 宿主层安全监控，见 docs/reference/host-security-monitoring.md
```

控制面整台重来看 [homelab-rebuild.md](../docs/runbooks/homelab-rebuild.md)，k3s 版本升级看
[k3s-cluster-upgrade.md](../docs/runbooks/k3s-cluster-upgrade.md)（`setup-k8s` / `join-worker` 只管首装，不会升级已装的 k3s）。
