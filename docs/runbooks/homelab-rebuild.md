# Homelab Control-Plane Rebuild (Ubuntu LTS cloud image)

> **触发条件**：控制面 VM 需要从干净镜像重来：系统层坏到修不动，或 Cilium 数据面变更后节点不稳定（见 § When to Use）。
> 镜像是当前 LTS（26.04）；文件名不带版本，换代时改的是镜像变量，不是这份文档。
> **成功判定**：K3s 起来 + Cilium 健康 + Gateway 通，见 § Validation。
> **回滚**：本文本身就是恢复流程；Cilium 侧回退见 § Rollback 的保守模式。
> 换宿主机（不只是重装 VM）看 [vm-host-migration.md](vm-host-migration.md)，两篇的恢复步骤相同。
> Last updated: 2026-12-31

## Goal

Rebuild the homelab **control-plane** VM (`k8s-node`, on `pve`) from the current Ubuntu LTS cloud image
(26.04), reinstall K3s, restore the data from the nightly backup, and reconnect it to oracle.

The image only matters when a VM is created. Existing VMs are moved to a new release in place
([os-release-upgrade.md](os-release-upgrade.md)); the VM resource ignores image changes
(`lifecycle.ignore_changes = [disk[0].file_id]`) because the provider would otherwise plan a full VM replacement.

⚠️ **本文只重建控制面**。worker `k8s-worker-106`（106 上的另一台 VM）不在本流程内：它会在控制面消失期间变
`NotReady`，控制面回来后用 `cd k8s/ansible && just join-worker` 重新入编（新集群 = 新 token，必须重跑）。
worker 上的 local-path 数据**不随控制面重建丢失**。

## When to Use

Use this runbook when the homelab node becomes unstable after Cilium datapath changes, especially if `dmesg` shows a `cilium-agent` BPF verifier bug on a development kernel.

## Expected Outcome

At the end of this runbook:

- Proxmox VM `k8s-node` is recreated from the Ubuntu LTS cloud image (26.04).
- `k3s-homelab` is reachable again, with the standard Cilium config (`kubeProxyReplacement: true` + Gateway API).
- Vault, `apps-pg` and the other backed-up local-path volumes are restored from restic.
- ClusterMesh, the ArgoCD spoke registration and the worker are reconnected.

## Important Notes

- ☠️ 控制面上所有应用数据都在 **`local-path`**，也就是**这台 VM 自己的盘上**：重建 VM = 这些数据全没
  （Vault raft、监控、`apps-pg`、Garage 等，清单见 [reference/storage.md](../reference/storage.md)）。
  **唯一安全网是 106 上的 restic 夜备**：开工前先确认仓库里有当天的新快照，恢复步骤见
  [backup-recovery.md](backup-recovery.md)。
  （`media` ns 的静态 NFS PV 不受影响，它们的真身在 106 的 ZFS 上；worker 上的 local-path PVC 也不受影响。）
- ☠️ **`k8s/helm/vault-keys.json` 要另存一份**：恢复出来的 raft 快照只认旧 unseal key，而 `just vault-init` 会直接覆盖这个文件。
- This does destroy the homelab cluster control plane and all in-cluster resources on the VM.
- The repo's active Proxmox task runner is `proxmox/terraform/justfile`.
- Homelab no longer relies on `ufw`; Cilium owns the datapath and the node should keep host firewalling disabled to avoid reboot-time loss of SSH / kube-apiserver reachability.
- `qemu-guest-agent` is part of the homelab baseline so Proxmox can inspect the guest even when SSH is unavailable.
- The Cilium config source of truth is `k8s/cilium/values.yaml` (applied by `just deploy-cilium`; see `k8s/cilium/README.md`).
- ArgoCD does not live here (its control plane is on oracle). Do not run `just deploy-argocd` for a homelab rebuild.

## Phase 0: Preflight

Run from the repo root:

```bash
cd /Users/matthew/projects/homelab
kubectl config current-context || true
git status --short
```

Check which image a new VM will be created from. The default lives in `variables.tf` (tracked in git);
the local `terraform.tfvars` should not override it:

```bash
cd /Users/matthew/projects/homelab/proxmox/terraform
grep -A3 'variable "cloud_image_id"' variables.tf   # default = "local:iso/ubuntu-26.04-cloudimg-amd64.img"
grep cloud_image_id terraform.tfvars || echo "no override (expected)"
```

## Phase 1: Download the Cloud Image

```bash
cd /Users/matthew/projects/homelab/proxmox/ansible
just download-cloud-image
```

This downloads (skipped if the file is already there; delete it first to get a fresher image):

```bash
/var/lib/vz/template/iso/ubuntu-26.04-cloudimg-amd64.img
```

## Phase 2: Destroy and Recreate the Proxmox VM

☠️ **First carry the R2 backend credentials into this shell.** Vault runs on this very VM, so
once it is destroyed `just` can no longer fetch the terraform backend credentials
([terraform-state.md](../reference/terraform-state.md) break-glass). Run every step below in this
same shell:

```bash
export VAULT_ADDR=https://vault.meirong.dev
eval "$(vault kv get -format=json secret/homelab/terraform-r2 | jq -r '.data.data | @sh "export AWS_ACCESS_KEY_ID=\(.access_key_id) AWS_SECRET_ACCESS_KEY=\(.secret_access_key) AWS_ENDPOINT_URL_S3=\(.endpoint)"')"
```

The VM has `protection = true`, so the PVE API refuses to delete it. Lift it on pve, then destroy
(the root has one VM, so a full `destroy` is "destroy only the K3s VM"):

```bash
ssh -i ~/.ssh/vgio root@192.168.50.4 qm set 100 --protection 0
cd /Users/matthew/projects/homelab/proxmox/terraform
just destroy
```

Recreate it from the cloud image (`apply` applies the saved plan, so `plan` comes first;
`protection` returns to `true` with it):

```bash
cd /Users/matthew/projects/homelab/proxmox/terraform
just plan
just apply
```

Validate the VM on Proxmox:

```bash
ssh -i ~/.ssh/vgio root@100.118.193.51 'qm status 100 && qm config 100 | sed -n "1,80p"'
```

## Phase 3: Reinstall K3s

Remove any stale local kubeconfig entries, then join the new VM to Tailscale:

```bash
cd /Users/matthew/projects/homelab/k8s/ansible
just remove-kubeconfig
just setup-tailscale
```

⚠️ The recipe prints a login link; approve it as `meirongdev@` so the node becomes an **untagged** user device
(a tagged one cannot see the shared DGX machines), then disable key expiry in the console. If the Tailscale IP is
no longer `100.94.186.7`, replace it across the repo and push before anything on oracle can reach homelab again.

Install K3s on the rebuilt VM:

```bash
cd /Users/matthew/projects/homelab/k8s/ansible
just setup-k8s
```

This also installs and enables `qemu-guest-agent`, and explicitly disables `ufw` on the node.
On 26.04 it also writes the AppArmor setting containers need (`k8s/ansible/tasks/apparmor-container-compat.yaml`):
without it the release's default stacks container profiles and processes cannot signal themselves.
Check after Phase 4 that `journalctl -k -b --no-pager -o cat | grep -c 'apparmor="DENIED" operation="signal"'` (on the node) is 0;
"all pods ready" stays green even when it is not.

It also writes the node DNS config pods depend on (`k8s/ansible/tasks/node-dns.yaml`) and resolves a name through it at the end.
If that check fails, see [dns-network-failure-recovery.md](dns-network-failure-recovery.md).

Fetch kubeconfig back to the local machine:

```bash
cd /Users/matthew/projects/homelab/k8s/ansible
just fetch-kubeconfig
```

Validate the cluster (the node stays `NotReady` until Phase 4 installs the CNI):

```bash
kubectl --context k3s-homelab get nodes -o wide
```

## Phase 4: Reinstall Cilium

Deploy Cilium, then the Gateway API CRDs (that recipe restarts the operator, so Cilium has to exist first):

```bash
cd /Users/matthew/projects/homelab/k8s/helm
just deploy-cilium
just deploy-gateway-api-crds
```

Validate Cilium:

```bash
cd /Users/matthew/projects/homelab/k8s/helm
just cilium-status
kubectl --context k3s-homelab -n kube-system get pods -l k8s-app=cilium
```

Confirm the running config (`KubeProxyReplacement: True`):

```bash
kubectl --context k3s-homelab -n kube-system exec ds/cilium -- cilium-dbg status --verbose | sed -n '1,30p'
```

## Phase 5: Restore Vault, ESO and the Data

Install Vault and ESO by hand (both are manual-helm); everything else on homelab comes back through ArgoCD in Phase 6.

```bash
cd /Users/matthew/projects/homelab/k8s/helm
just deploy-vault
```

⚠️ `vault-0` stays in `ContainerCreating` until the `vault-auto-unseal` Secret exists. Create it from the saved
`vault-keys.json`: `just vault-backup-keys`, then `just vault-setup-auto-unseal`. Then initialise Vault, restore the raft
snapshot and unseal with the **old** key as described in [backup-recovery.md](backup-recovery.md), and put the old
`vault-keys.json` back in place.

```bash
just deploy-eso
just setup-vault-eso
```

## Phase 6: Reconnect to oracle and the Worker

1. Bootstrap the identity ArgoCD uses to manage homelab, and write the new cluster CA back
   ([argocd-control-plane-on-oracle.md § bootstrap 依赖](argocd-control-plane-on-oracle.md)). ArgoCD on oracle then
   re-creates the homelab Applications' resources; nothing needs `kubectl apply`.
2. Restore the remaining data (`apps-pg` dumps, SurrealDB, sqlite, Garage) once the workloads exist
   ([backup-recovery.md](backup-recovery.md)).
3. Reconnect the mesh and the worker, then verify:

```bash
cd /Users/matthew/projects/homelab/k8s/helm
just homelab-recover
just connect-clustermesh 100.94.186.7:32379 100.107.166.37:32379

cd ../ansible
just join-worker
just verify-node
```

4. Check the ingress path with [cilium-gateway-cutover.md](cilium-gateway-cutover.md) Phase 4 / 5. Old hostnames answering 200
   is not proof: a **new** HTTPRoute must get a `.status`.

## Validation Checklist

```bash
kubectl --context k3s-homelab get nodes
kubectl --context k3s-homelab get pods -A
kubectl --context k3s-homelab -n kube-system get pods
kubectl --context k3s-homelab -n kube-system exec ds/cilium -- cilium-dbg status --brief
kubectl --context oracle-k3s -n argocd get applications
```

Success means:

- both nodes are `Ready`, and the homelab Applications are Synced / Healthy
- no recurring `cilium-agent` crash loops
- kube-apiserver is stable over repeated checks
- no new verifier bug in `dmesg`

## Rollback

If the rebuilt node is still unstable:

1. Stay on the LTS image (do not switch to a development kernel to chase a fix)
2. Capture fresh `dmesg` and `journalctl -u k3s -u tailscaled` output before any further changes
3. If `dmesg` shows the `cilium-agent` BPF verifier bug, fall back to Cilium's **conservative mode**: set
   `kubeProxyReplacement: false` and `gatewayAPI.enabled: false` in `k8s/cilium/values.yaml` and re-run
   `just deploy-cilium`. ⚠️ k3s runs with `disable-kube-proxy: true` (`/etc/rancher/k3s/config.yaml`), so with KPR off you must
   also drop that line and restart k3s, or no ClusterIP works. Every homelab hostname stays down in this mode (ingress is
   the Cilium Gateway); it is only a way to get a stable node, so revert all three once the kernel is fixed

## Follow-up

After the rebuild succeeds, add a short timeline and root-cause note under `docs/records/` describing:

- why the node had to be rebuilt
- which image it was rebuilt from
- anything the restore missed
