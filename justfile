# 仓库根入口 —— 只做两件事：一处看全所有配方，一处冒烟全部 justfile。
#
# 日常仍然可以 `cd k8s/helm && just deploy-cilium`，两种写法等价：`mod` 执行时会切到
# 子目录，所以配方里的相对路径（`values/…`、`../../argocd/…`）行为完全一致（2026-09-02 实测）。
# 从根跑就是 `just helm deploy-cilium`。
#
# 为什么要它：子 justfile 散在多个目录（本文件 mod 的全部成员），`just --list` 一次只看得见一个，
# 新来的人（和 agent）不翻目录树就不知道有哪些配方；CI 的冒烟也从循环变成一条命令。
#
# ⚠️ 加子目录 justfile 时记得在这里加一行 `mod`，否则它不在根的视野里。
# ☠️ 别把实际配方写进本文件：那会制造「同一个操作两个入口」，正是本仓库反复清理的那类重复。

mod ansible 'k8s/ansible/justfile'                    # K3s 装机 / 加 worker / kubeconfig（homelab）
mod helm 'k8s/helm/justfile'                          # 应用部署、Vault、ArgoCD、Cilium（homelab）
mod oracle 'cloud/oracle/justfile'                    # oracle-k3s：节点、CNI、bootstrap、巡检
mod oracle-ansible 'cloud/oracle/ansible/justfile'    # oracle 节点预配剧本
mod vps-ansible 'cloud/vps-1/ansible/justfile'          # 公网 VPS vps-1：入网 / sshd / 防火墙 / 补丁
mod oracle-terraform 'cloud/oracle/terraform/justfile'  # oracle OCI 基础设施（2026-09-06 前是 Makefile）
mod oracle-cloudflare 'cloud/oracle/cloudflare/justfile'  # oracle 侧 Tunnel terraform
mod cloudflare 'cloudflare/terraform/justfile'        # homelab 侧 DNS + Tunnel + WAF terraform
mod tailscale 'tailscale/terraform/justfile'          # ACL + 预授权密钥
mod vault 'vault/terraform/justfile'                  # Vault 认证方式 / policy / audit / 引擎（KV 的值不在这里）
mod proxmox 'proxmox/terraform/justfile'              # pve 上的 VM 预配
mod proxmox-storage 'proxmox/terraform-storage/justfile'  # 106 上的 worker VM 预配
mod proxmox-ansible 'proxmox/ansible/justfile'        # pve / 106 宿主机配置
mod macbook 'macbook/ansible/justfile'                # 远程无头 Mac：M2 MacBook + Mac Studio
mod aiven 'aiven/terraform/justfile'                  # Aiven free-tier PostgreSQL（外部库，与集群内 apps-pg 无关）


# 渲染检查不在这里：它要联网拉 16 个 chart、约 2 分钟，单独跑 `just check-render`。
# 本仓库的全部本地检查（与 CI 同一批脚本）。push 前跑一遍
check:
    #!/usr/bin/env bash
    set -uo pipefail
    fail=0
    for s in check-docs check-terminology check-manifests check-version-pairs check-public-ips check-embedded-scripts; do
        echo "── $s"
        uv run --with pyyaml python scripts/$s.py || fail=1
    done
    # 告警规则单元测试要 docker（或本机 promtool）；都没有时脚本自己跳过并提示，CI 用 --require 必跑。
    echo "── test-alert-rules（promtool）"
    uv run --with pyyaml python scripts/test-alert-rules.py || fail=1
    echo "── justfile 冒烟（just --list，含全部子模块）"
    just --list >/dev/null || fail=1
    # CI 的 static-checks 查 terraform fmt，本地以前不查：2026-12-07 一行注释没对齐，main 红了一下午。
    # 只喂已跟踪的文件：本地被 gitignore 的 terraform.tfvars 不该拦 push（CI 的干净 checkout 里本来就没有）。
    # 已删除但还没提交的文件仍在索引里，要跳过（否则 fmt 报 No file or directory）。
    echo "── terraform fmt（已跟踪的 .tf / .tfvars / .tftest.hcl）"
    if command -v terraform >/dev/null 2>&1; then
        git ls-files -z '*.tf' '*.tfvars' '*.tftest.hcl' \
            | while IFS= read -r -d '' f; do if [ -e "$f" ]; then printf '%s\0' "$f"; fi; done \
            | xargs -0 terraform fmt -check -list=true \
            || { echo "   修：对上面列出的文件跑 terraform fmt"; fail=1; }
    else
        echo "   ⚠️ 未装 terraform，跳过。CI 的 static-checks 仍会查"
    fi
    # 密钥扫描：公开仓库里这一道必须在 push 前拦（CI 的 secret-scan.yml 跑在 push 之后，
    # 命中时已经公开了）。扫的是 git 历史而不是工作区：`dir` 模式不认 .gitignore，
    # 会把本地 .env 里的真 token 报出来；pre-push 时要推的内容都已是提交。
    echo "── gitleaks（git 历史，含尚未 push 的提交）"
    if command -v gitleaks >/dev/null 2>&1; then
        gitleaks git --config .gitleaks.toml --redact --no-banner --log-level warn . || fail=1
    else
        echo "   ⚠️ 未装 gitleaks，跳过（brew install gitleaks）。CI 仍会扫，但那时已经推到公开仓库了"
    fi
    if [ "$fail" -ne 0 ]; then
        echo ""
        echo "❌ 有检查未通过。规则背景：docs/RULES.md（文档）· docs/reference/manifest-safety-checks.md（清单）"
        exit 1
    fi
    echo ""
    echo "✅ 全部本地检查通过"
    echo "   ⚠️ 结构合规 ≠ 内容正确：文档与集群漂移、值写错层级这两类只能实测。"

# 告警规则单元测试：scripts/alert-rule-tests/*.test.yaml → promtool（docker，镜像钉现网版本）
test-alert-rules:
    uv run --with pyyaml python scripts/test-alert-rules.py --require

# 渲染 ArgoCD 全部 App 并过 schema（要联网 + kubectl/helm/kubeconform，约 2 分钟）
check-render:
    uv run --with pyyaml python scripts/render-manifests.py
