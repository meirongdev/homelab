# 对标 Mafyuh/iac 的 GitOps 与 CI 增强评估

> 日期: 2026-09-26
> 状态: 📐 待拍板（同批已落地 ArgoCD 告警与 gitleaks，见 [CHANGELOG 2026](../changelog/2026.md) 2026-09-26；以下三项均会改变既有边界；ROADMAP #19）
> 结论: 视维护窗口与协作流程（是否改走 PR）逐项决定是否采纳。

## 候选项

1. **manual-helm 四件套建「只对账不同步」的 ArgoCD App**（不配 `automated`）：
   - 收益：把「提交 ≠ 部署」从靠记忆变成 ArgoCD UI 上的 `OutOfSync`，部署变成点一次 Sync；`ArgoCDAppOutOfSync` 已按 autosync 过滤不会误报。
   - 前置：按 [manual-helm-to-argocd-adoption.md](../decisions/manual-helm-to-argocd-adoption.md) 核对渲染等价性（justfile 里的 `--set` 须搬进 values）。
   - 顺序：ESO → ArgoCD 自管 → Vault → Cilium 最后（oracle 的 Cilium 同步出错会切断 ArgoCD 自身网络）。
2. **k3s 升级交 `system-upgrade-controller`**：
   - 收益：Plan CR 版本改一处、执行交给控制器。
   - 边界：先试 oracle 与 worker；两个集群都只有一个 server，仍有 API 停机窗口。现在的做法是照 [k3s-cluster-upgrade.md](../runbooks/k3s-cluster-upgrade.md) 逐台手动升。
3. **PR 评论贴渲染 diff**：
   - 做法：`render-manifests.py --out` 跑 base/head 两遍再 diff（同 Mafyuh 的 flux-diff）。
   - 前置：当前主要直推 `main`、几乎无 PR，待改走 PR 流程再实施，否则无读者。
