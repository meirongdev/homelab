# Zones served by this repo — the same file cloudflare/terraform reads (which also owns each
# zone's WAF). Only the tunnel routes come from it here.
locals {
  zones = yamldecode(file("${path.module}/../../../cloudflare/zones.yaml")).zones
}

# Only for var.terraform_managed_dns below, whose names are meirong.dev subdomains.
data "cloudflare_zone" "meirong" {
  filter = {
    name = "meirong.dev"
  }
}

# Cloudflare Tunnel Configuration (oracle-k3s)
#
# One WILDCARD route per zone: everything CNAME'd to this tunnel is forwarded to the cluster's
# Cilium gateway, which host-routes by HTTPRoute (404 for a host with no matching route).
# external-dns (oracle-k3s, txtOwnerId=oracle-externaldns) creates each subdomain's CNAME
# from its HTTPRoute, so adding a subdomain is just writing an HTTPRoute — no per-host tunnel
# entry (before 2026-07-20 there were explicit per-host rules driven by var.ingress_rules).
# ⚠️ `*.<zone>` does not match the zone apex itself; an apex served from this cluster would need
# its own hostname rule.
resource "cloudflare_zero_trust_tunnel_cloudflared_config" "oracle" {
  account_id = var.cloudflare_account_id
  tunnel_id  = var.tunnel_id

  config = {
    # No origin_request.no_tls_verify, on purpose (removed 2026-10-27) — same reasoning as the
    # homelab tunnel in cloudflare/terraform/main.tf: the origin is plain http://, and the eMudhra
    # advisory warns against turning off origin certificate verification.
    ingress = concat(
      [for zone in local.zones : {
        hostname = "*.${zone}"
        service  = var.gateway_service
      }],
      # Catch-all (apex or a host with no CNAME to this tunnel — shouldn't normally arrive).
      [{
        service = "http_status:404"
      }],
    )
  }
}

# DNS records for subdomains that TERRAFORM manages directly.
#
# external-dns (oracle-k3s, gateway-httproute source) now owns the DNS for every subdomain
# fronted by an HTTPRoute — the existing records were migrated to it on 2026-07-20 (ownership
# TXT pre-seeded, then `state rm`'d out of here). So this set is empty. Only put a hostname in
# var.terraform_managed_dns if its DNS must NOT be owned by external-dns.
resource "cloudflare_dns_record" "subdomains" {
  for_each = var.terraform_managed_dns

  zone_id = data.cloudflare_zone.meirong.id
  name    = each.value
  content = "${var.tunnel_id}.cfargotunnel.com"
  type    = "CNAME"
  proxied = true
  ttl     = 1
}
