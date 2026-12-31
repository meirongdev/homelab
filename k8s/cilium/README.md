# Cilium (homelab)

Cilium is the CNI for the homelab K3s cluster (eBPF + VXLAN, kube-proxy replacement,
Gateway API, Hubble, ClusterMesh peer to oracle-k3s). `values.yaml` here is the source of
truth; oracle has its own file at `cloud/oracle/values/cilium.yaml`.

> **Not managed by ArgoCD.** Cilium, Vault, ESO and ArgoCD itself are installed with Helm by
> hand: a commit does not deploy anything. ArgoCD must not own the CNI.

## Version

- Chart `cilium/cilium`, version pinned by `cilium_version` in the repo-root `versions.just` (shared with
  oracle). It is paired with `gateway_api_version` in the same file: check that one on every Cilium bump.

## Apply / upgrade

```bash
cd k8s/helm
just deploy-gateway-api-crds   # ☠️ required pair: with missing CRDs old routes keep serving, new routes silently return 503
just deploy-cilium             # pins the version, --reset-values, restores the live cilium-ca, refreshes Hubble certs
just connect-clustermesh 100.94.186.7:32379 100.107.166.37:32379   # ☠️ required after every deploy, on either side
```

Do not run a bare `helm upgrade`: without `--version` it jumps to the latest chart, and without the
live `cilium-ca` (kept out of git) it breaks ClusterMesh trust. Acceptance steps for the whole ingress
path are in [cilium-gateway-cutover.md](../../docs/runbooks/cilium-gateway-cutover.md).

## Before you bump `cilium_version` (even a patch)

☠️ A patch bump is not automatically safe: chart **defaults** move between patch releases and the
release notes do not say so. 1.20.0 → 1.20.5 silently flipped `envoy.xdsMode` from `ads` to `split`
(and moved Envoy 1.37 → 1.39) for any values file that did not pin it. Do this first:

```bash
for v in <old> <new>; do
  helm template cilium cilium --repo https://helm.cilium.io/ --version $v -n kube-system \
    -f k8s/cilium/values.yaml --set tls.caBundle.enabled=false > /tmp/cilium-$v.yaml
done
# compare the ConfigMaps *structurally* (cilium-config, cilium-envoy-config bootstrap JSON),
# not just image tags; TLS secrets differ on every render, ignore them
```

Then: deploy one cluster, run `just connect-clustermesh …` (every `--reset-values` deploy drops
cross-cluster trust), compare the HTTP status of **every routed hostname** against a baseline taken
before (a Gateway canary only proves route status, not forwarding), soak a few minutes, then the next
cluster. Gate on the Gateway API CRD pair (`versions.just`, check V3) and on the minor being inside
Cilium's tested Kubernetes range (1.20: 1.33–1.36) before raising k3s.

After a config change that affects Gateway API translation, the operator regenerates
the `CiliumEnvoyConfig`; Envoy picks it up via xDS (no envoy restart needed).

## Notable settings

- **`gatewayAPI.enableAppProtocol: true`** — makes Cilium honour Service `appProtocol`
  (`kubernetes.io/h2c` → explicit h2c upstream)，任何 gRPC/h2c 后端过网关都依赖它。
  关掉会让这类后端 404（[ZITADEL console 那次](../../docs/records/2026-06-07-zitadel-console-grpc-404.md)）。
  homelab 现在没有 h2c 后端，刻意保留以备以后的 gRPC 服务。
- **`envoy.xdsMode: ads`** — pinned explicitly (2026-11-20). Live clusters run ADS; the chart's
  own default changed between 1.20.0 and 1.20.5, so an unpinned file silently switches mode.
- **ClusterMesh** to oracle-k3s (`100.107.166.37:32379`, KVStoreMesh). The shared CA
  (`cilium-ca` secret) must be preserved/restored on reinstall or clustermesh trust breaks.

## Verify

```bash
kubectl --context k3s-homelab -n kube-system exec ds/cilium -c cilium-agent -- cilium status
# h2c 是否生效：只在网关后面有 appProtocol=kubernetes.io/h2c 的后端时适用，该后端的 envoy cluster 应显示
# explicitHttpConfig.http2ProtocolOptions；homelab 现在没有这种后端，grep 为空是正常的
kubectl --context k3s-homelab -n kube-system get ciliumenvoyconfig cilium-gateway-homelab-gateway -o yaml \
  | grep -B1 -A2 'http2ProtocolOptions'
```
