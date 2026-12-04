# ZITADEL — 身份 / SSO

自托管 OIDC 身份提供商，作为整站 SSO（应用经 oauth2-proxy / 直接 OIDC 接入，`auth.meirong.dev`），
跑在 oracle-k3s 集群。

## 目录

```
zitadel/
├── .env.example  # 脚本的配置模板；复制成 zitadel/.env（gitignored，chmod 600）
└── scripts/      # 幂等的 REST 配置脚本：项目与角色、OIDC 应用、GitHub IdP、登录策略、SMTP
```

ZITADEL 实例里的配置（项目、角色、应用客户端、IdP、登录策略、SMTP）**全部由 `scripts/` 下发**，
可重复跑。它们以服务用户 `terraform-smtp`（名字是历史遗留）的 PAT 调 REST API，PAT 从 `zitadel/.env`
或环境变量 `ZITADEL_TOKEN` 读；没有这个用户时先跑一次 `scripts/bootstrap-service-user.sh`。

不用 Terraform：provider 走 gRPC，写操作的响应过 Cloudflare edge 会丢 trailers，直连又过不了
ZITADEL 的实例域名检查。曾经的 `zitadel/terraform/`（只有一个 SMTP 资源、从未 apply）已于 2026-12-04 删除。

## 详见

- 各脚本的用途与用法：[docs/reference/identity.md](../docs/reference/identity.md)
- 踩坑记录: [docs/records/2026-06-07-zitadel-console-grpc-404.md](../docs/records/2026-06-07-zitadel-console-grpc-404.md)
