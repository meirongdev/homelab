# =============================================================================
# Cache Rules（phase: http_request_cache_settings）
# 和 waf.tf 一样每个 zone 一套、覆盖该 zone 下全部子域名。Free 档每个 zone 10 条。
# =============================================================================

resource "cloudflare_ruleset" "cache_rules" {
  for_each = toset(local.zones)

  zone_id     = data.cloudflare_zone.zones[each.key].id
  name        = "Cache Rules"
  description = "Cache rules for ${each.key}"
  kind        = "zone"
  phase       = "http_request_cache_settings"

  rules = [
    # Rule 1: 让 .wasm 也能进 CDN 缓存。
    #
    # Cloudflare 默认只缓存一张固定扩展名表（js/css/图片/字体……），**不含 wasm**：
    # 即使源站给了 `Cache-Control: public, max-age=31536000, immutable`，响应仍是
    # `cf-cache-status: DYNAMIC`，每次都回源。pdf.meirong.dev（BentoPDF）每个工具页都会拉
    # 8.6MB 的 /pymupdf-wasm/pyodide.asm.wasm，nginx 还要现场 gzip 一遍；2026-12-16 凌晨
    # Meta 的 meta-webindexer 渲染式爬取约 900 个页面，把 bentopdf 200m 的 CPU 上限压满、
    # 探针超时被连杀两次。robots.txt 早就 Disallow 了 *.wasm，可渲染式爬虫把它当页面
    # 子资源加载，robots 管不到。
    #
    # 只把 wasm 设成「可缓存」，不覆盖 TTL：缓存多久仍听源站的 Cache-Control，
    # 源站给 no-store / private 的照样不缓存，行为与默认表里的 js 完全一致。
    # 按扩展名而不按主机名，以后别的 wasm 站（squoosh 等）不用再来这里加一行。
    {
      action      = "set_cache_settings"
      expression  = "(http.request.uri.path.extension eq \"wasm\")"
      description = "Make .wasm eligible for cache (not in Cloudflare's default extension list)"
      enabled     = true
      action_parameters = {
        cache = true
      }
    },
  ]
}
