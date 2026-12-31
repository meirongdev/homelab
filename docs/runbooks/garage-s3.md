# Runbook — Garage（S3 对象存储）：首次引导、日常核查与恢复

> Last updated: 2026-12-31
>
> **触发条件**：① 首次部署 Garage（或 PVC 丢失后重建）；② 给新应用开桶和 key；③ 怀疑备份没覆盖到
> Garage；④ Garage 起不来 / 元数据库损坏 / 数据卷丢失，需要从快照或 restic 恢复；⑤ 要用管理 UI 看一眼。
> **成功判定**：`kubectl --context k3s-homelab -n garage rollout status deploy/garage` 完成（Ready 就是
> `/health` 200，即 layout 已生效）；第 3 步的冒烟测试 PUT/GET/DELETE 都对；夜备日志里有
> `[backup]   garage snapshot fresh: <时间戳>`，且没有任何 `[warn] garage` 行。
> **回滚**：第 0–3 步：`git revert` 引入 `k8s/helm/manifests/garage/` 的提交并 push。☠️ `garage-data`
> 带 `Prune=false` **不会**随之删除，数据要自己清（见 [add-service.md](add-service.md) 的退役一节）。
> 第 5 步属恢复类，本身即回滚路径。
> **集群**：homelab · ns `garage` · 清单 [`k8s/helm/manifests/garage/`](../../k8s/helm/manifests/garage/) ·
> 选型与取舍 [decisions/self-hosted-s3-garage.md](../decisions/self-hosted-s3-garage.md)

Garage 单节点（`replication_factor = 1`）**没有第二份副本**：`garage-data` 这个 local-path 卷加上
restic 就是全部的安全网，而且 Garage **不支持对象版本控制**，误删误覆盖的唯一后悔药是 restic。

本文的配置、安全上下文、快照 API 和「restic 备份 → 恢复 → 起新实例读回对象」整条路径，
2026-12-07 用线上同一个镜像 digest 在本地容器里实测过（含写入中途 `SIGKILL`：确认写入的对象全部完好、
被打断的不留半截）。**集群上的第 5 步搬运（ssh + tar）没有演练过**，第一次做时逐步核对。

## 第 0 步：先写 Vault（在提交清单之前）

`secret/homelab/garage` 不存在时 ExternalSecret 一直 NotReady，Pod 卡在 `CreateContainerConfigError`。
三个键都是硬要求：`rpc_secret` 必须是 32 字节 hex，另两个随意。口令不进 argv（Tetragon 把 argv 送进
Loki）：`printf` 是 shell 内建命令，`vault kv put … -` 从 stdin 读 JSON。

```bash
export VAULT_ADDR=https://vault.meirong.dev     # 人员 token：just vault login
printf '{"rpc_secret":"%s","admin_token":"%s","metrics_token":"%s"}' \
  "$(openssl rand -hex 32)" "$(openssl rand -base64 32)" "$(openssl rand -base64 32)" \
  | vault kv put secret/homelab/garage -
vault kv get -format=json secret/homelab/garage | jq -r '.data.data | keys[]'   # 只看键名：admin_token metrics_token rpc_secret
```

⚠️ 已经在跑之后再重写这个路径：三个值都只活在 Pod 的环境变量里，ESO 同步（≤1h）后要重启 Pod 才生效。
`rpc_secret` 单节点换了无害；`admin_token` 换了，夜备那份（`backup/garage-admin`）也随 ESO 更新，
两边没对齐的那一晚只是显式快照失败（warn），数据与 S3 key 都不受影响。

## 第 1 步：部署

push 后 ArgoCD 的 `garage` App 自动同步（[`argocd/applications/garage.yaml`](../../argocd/applications/garage.yaml)）。

```bash
kubectl --context oracle-k3s -n argocd get application garage            # Synced；首次引导前 Health 会是 Progressing
kubectl --context k3s-homelab -n garage get externalsecret,pod -o wide    # SecretSynced=True；Pod Running 但 0/1，在 k8s-node 上
```

**首次引导前 Pod 是 Running + NotReady，这是预期**：就绪探针看 `/health`，没有 layout 时它返回 503。
存活探针用的是 TCP，所以不会被反复杀。

## 第 2 步：引导 layout（每个新集群只做一次）

```bash
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage status 2>/dev/null   # 一行 NO ROLE ASSIGNED
NODE=$(kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage status 2>/dev/null | awk '/NO ROLE ASSIGNED/{print $1}')
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage layout assign -z dc1 -c 20G "$NODE"
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage layout apply --version 1
kubectl --context k3s-homelab -n garage rollout status deploy/garage   # 变 Ready = /health 200
```

- 镜像是 scratch：只有 `/garage` 一个二进制，没有 shell。所有运维都是 `kubectl exec deploy/garage -- /garage …`。
- `-c 20G` 单节点时被忽略（官方 quick-start 原话），写多少都行；`-z` 是区域名，随便起。
- CLI 的 INFO 日志走 stderr，所以上面加 `2>/dev/null` 才好 `awk`。

## 第 3 步：开桶、开 key、冒烟测试

```bash
G="kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage"
$G bucket create exam-assets
$G key create exam-website                 # ⚠️ 输出里有 Secret key，别贴进聊天 / 工单
$G bucket allow --read --write exam-assets --key exam-website
$G bucket info exam-assets                 # KEYS 段里是 RW + exam-website
```

key 的 secret 存在 Garage 的元数据里（随备份走），以后随时能取回：`$G key info exam-website --show-secret`。
权限只有桶级的 read / write / owner（没有 bucket policy，也没有前缀级权限），一个应用一把 key 一个桶。

冒烟测试（Mac 上，curl ≥ 8.3 才有 `--variable`；key 只进环境变量不进 argv）：

```bash
kubectl --context k3s-homelab -n garage port-forward svc/garage 3900:3900 >/dev/null &
INFO=$(kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage key info exam-website --show-secret 2>/dev/null)
export AK=$(printf '%s\n' "$INFO" | awk -F': *' '/^Key ID/{print $2}')
export SK=$(printf '%s\n' "$INFO" | awk -F': *' '/^Secret key/{print $2}')
S3() { curl -s --variable %AK --variable %SK --expand-user '{{AK}}:{{SK}}' --aws-sigv4 'aws:amz:garage:s3' "$@"; }
echo hello > /tmp/garage-smoke.txt
S3 -o /dev/null -w '%{http_code}\n' -T /tmp/garage-smoke.txt http://127.0.0.1:3900/exam-assets/smoke.txt   # 200
S3 http://127.0.0.1:3900/exam-assets/smoke.txt                                                              # hello
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3900/exam-assets/smoke.txt                        # 403（匿名）
S3 -o /dev/null -w '%{http_code}\n' -X DELETE http://127.0.0.1:3900/exam-assets/smoke.txt                   # 204
kill %1; unset AK SK INFO
```

### 应用怎么接

| 项 | 值 |
|---|---|
| 端点（集群内） | `http://garage.garage.svc:3900`；Mac 上 `kubectl port-forward svc/garage 3900:3900` |
| region | `garage`（与 `garage.toml` 的 `s3_region` 一致，签名要用它） |
| 寻址 | **path-style**（没配 `root_domain`，不支持 vhost 风格）：AWS SDK v3 要 `forcePathStyle: true` |
| 凭据 | 第 3 步的 key，写进该应用自己的 Vault 路径（`secret/homelab/<app>`），经 ExternalSecret 下发 |

不对外：没有 HTTPRoute。试卷类版权资料必须经应用鉴权后返回，预签名 URL 虽然支持，但没有公网端点它也用不上。

## 第 4 步：确认备份真的覆盖到它

夜备（homelab 控制面 `restic-backup`，03:00）怎么备 Garage，写在
[`backup-script.yaml`](../../backup/overlays/homelab/backup-script.yaml) 的 2g 段：

1. 先 `POST /v2/CreateMetadataSnapshot?node=self`（同步，返回时快照已落盘），再确认
   `meta/snapshots/` 里真有 5 分钟内的新快照；
2. 第 3 步把整个 `garage-data` 目录交给 restic，`--exclude` 掉热的 `meta/db.sqlite*`。备份里有：
   `meta/snapshots/<UTC 时间戳>/db.sqlite`（一致快照）、`data/`（数据块）、`node_key`、`cluster_layout` 等。

两个容易误解的点：

- **小对象不在 `data/` 里**：Garage 把很小的对象直接内联进元数据库（本地实测一个 11 字节的文本就是这样）。
  所以元数据快照不只是「索引」，丢了它连小文件本体都没了。
- 快照布局是**每份一个目录**（`snapshots/<时间戳>/db.sqlite`），官方恢复文档写成了单个文件，与 v2.6.0 实际不符。
- 显式触发失败时只 warn：`metadata_auto_snapshot_interval = "6h"` 保证目录里总有 ≤6h 前的一致快照。

手动跑一次并核对：

```bash
just helm backup-run
kubectl --context k3s-homelab -n backup get jobs --sort-by=.metadata.creationTimestamp | tail -1
kubectl --context k3s-homelab -n backup logs job/<上一行的 job 名> | grep -E 'garage|restic backup|snapshot .* saved'
#   期望：[backup]   garage snapshot fresh: 2026-…Z  且没有 [warn] garage
```

月度恢复演练（[`restore-drill-script.yaml`](../../backup/overlays/homelab/restore-drill-script.yaml) 第 4 段）
会恢复最新那份元数据快照，判 `integrity_check`、表数、以及快照时间戳 ≤ 48h。

## 第 5 步：恢复

先分清坏的是什么：

| 现象 | 走哪条 |
|---|---|
| Pod CrashLoop，日志是 SQLite / 元数据相关错误，卷还在 | **5a**：用卷里自带的快照，不碰 restic |
| 卷没了（PVC 被删、k8s-node 重装）或 5a 两份快照都坏 | **5b**：从 restic 恢复整目录 |
| 只是误删 / 误覆盖了几个对象 | 没有版本控制可回滚：按 5b 把目录恢复到**临时位置**，起一个临时 Garage 把对象读出来再写回，别覆盖线上卷 |

两条路都要先停 Garage：**改 Git 里的 `replicas: 0` 再 push**（别手工 `scale`，selfHeal 会打回来），等 Pod 消失：

```bash
kubectl --context k3s-homelab -n garage wait --for=delete pod -l app=garage --timeout=180s
PVDIR=$(ssh -i ~/.ssh/vgio ubuntu@10.10.10.10 "sudo sh -c 'ls -d /var/lib/rancher/k3s/storage/*_garage_garage-data'")   # local-path 目录 = pvc-<uid>_garage_garage-data
```

### 5a：用卷里的元数据快照

```bash
ssh -i ~/.ssh/vgio ubuntu@10.10.10.10 "sudo ls -1 $PVDIR/meta/snapshots"     # 最多两份，目录名是 UTC 时间戳
SNAP=<选最新的那个>
ssh -i ~/.ssh/vgio ubuntu@10.10.10.10 "sudo sh -c 'cd $PVDIR/meta && mkdir -p /root/garage-broken && mv db.sqlite db.sqlite-wal db.sqlite-shm /root/garage-broken/ 2>/dev/null; cp -a snapshots/$SNAP/db.sqlite db.sqlite && chown 1000:1000 db.sqlite'"
```

### 5b：从 restic 恢复整目录

restic 仓库怎么进、口令在哪，见 [backup-recovery.md](backup-recovery.md) 的「恢复」一节（106 上以 root
`restic -r /storage/restic`）。Garage 在控制面那份快照里（`--host homelab`），路径是
`/localpath/pvc-<旧 uid>_garage_garage-data`：

```bash
# 在 106 上（root）：找路径 → 恢复到临时目录
restic -r /storage/restic ls latest --host homelab | grep 'garage-data$'   # 别加 -m1 / head：提前关管道会留下仓库锁
restic -r /storage/restic restore latest --host homelab --include <上一行的路径> --target /tmp/garage-restore
# 从 Mac 把恢复出的目录灌进新卷（PVC 重建过就先让新 Pod 跑一次以建出目录，再按上面停掉、重取 PVDIR）
ssh -i ~/.ssh/vgio root@192.168.50.106 "tar -C /tmp/garage-restore<上面的路径> -cf - ." \
  | ssh -i ~/.ssh/vgio ubuntu@10.10.10.10 "sudo tar -C $PVDIR -xpf -"
# 备份里没有热的 db.sqlite（被刻意排除），用最新快照顶上
ssh -i ~/.ssh/vgio ubuntu@10.10.10.10 "sudo sh -c 'cd $PVDIR/meta && L=\$(ls -1 snapshots | sort | tail -1) && cp -a snapshots/\$L/db.sqlite db.sqlite && chown -R 1000:1000 $PVDIR'"
```

### 两条路的收尾

Git 里改回 `replicas: 1` 并 push，然后：

```bash
kubectl --context k3s-homelab -n garage rollout status deploy/garage
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage status 2>/dev/null   # 节点 ID 与原来一致，layout 不用重做
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage bucket list
```

再跑第 3 步的冒烟测试。快照之后才写进去的对象会丢（RPO = 距上一份快照的时间）；
它们的数据块可能还在 `data/` 里但没有元数据引用，Garage 的后台任务会当作孤块回收。

## 打开管理 UI（只经 port-forward）

v2.6.0 自带 Web 管理界面「Garage Web Admin」，在管理端口 3903 的 `/ui/`，能看集群状态、桶和 key。它**不对外开放**，
原因和各入口的鉴权方式见 [ADR](../decisions/self-hosted-s3-garage.md#鉴权面与管理-ui)。要用时在 Mac 上：

```bash
kubectl --context k3s-homelab -n garage port-forward svc/garage 3903:3903      # 前台挂着，用完 Ctrl-C
# 另开一个终端：发一个 1 小时后失效的临时 token（-q 只打印 token），在 http://localhost:3903/ui/ 登录时粘贴
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage admin-token create --expires-in 1h -q ui-tmp 2>/dev/null
# 用完删掉，再确认只剩配置里的两个
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage admin-token delete --yes ui-tmp
kubectl --context k3s-homelab -n garage exec deploy/garage -- /garage admin-token list 2>/dev/null   # 只剩 admin_token、metrics_token 两行
```

- **别拿 Vault 里的 `admin_token` 登录**：UI 会把 token 存在浏览器里，而 `admin_token` 全权、永不过期。临时 token 到点就作废。
- 临时 token 默认 scope 是 `*`，全权，能发 key、删桶。只想看的话，用 `--scope` 限成只读的那几个管理 API 函数
  （函数名见 `admin-token create --help`）。
- 忘了删的，过期后可以用 `admin-token delete-expired` 一次清掉。
- 2026-12-07 线上实测过：临时 token 调 `/v2/GetClusterHealth` 返回 200，不带 token 返回 403，`delete --yes` 能删掉。

## 升级 Garage

先读 [release notes](https://git.deuxfleurs.fr/Deuxfleurs/garage/releases)：大版本会迁元数据 schema，**不可逆**。
升级前手动跑一次第 4 步的 `just helm backup-run` 拿到一份新鲜备份，再改
[`garage.yaml`](../../k8s/helm/manifests/garage/garage.yaml) 里的 digest，push 后跑第 3 步冒烟测试。
