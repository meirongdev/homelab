#!/bin/bash
# 由 playbooks/brew-upgrade.yaml 拷到每台的 ~/.cache/homelab/ 再跑（入口：just brew-upgrade）。
# 用法：brew-upgrade.sh [--dry-run] <扣着不升的 formula>...
# macOS 的 /bin/bash 是 3.2：别用 mapfile、关联数组、${x,,}。
#
# 无人值守、不卡住：
#   - stdin 接 /dev/null；SUDO_ASKPASS=/usr/bin/false 让 brew 改用 `sudo -A`，要密码的 cask 当场失败，
#     不在那等一个没人输的密码（失败的留在 LEFT 里，自己去终端升）
#   - curl 低于 50KB/s 持续 60 秒就断开、重试、续传（HOMEBREW_CURLRC）。2026-12-16 ghcr 的 CDN 把 brew 的
#     curl 卡在个位数 KB/s 不动，新开的连接却有几十 MB/s
#   - 总时限归 playbook 的 async：超时整组杀掉。被 SIGKILL 时 trap 不跑，临时 pin 由 playbook 的 always 解开
#
# 扣着不升：参数里的 formula（常驻服务），外加 omlx 依赖的 python@3.x —— OMLX 真正 listen 的是它的
# Python.app，应用防火墙按签名放行，换了版本从 tailnet 进来的连接会被静默挂起（firewall.yaml）。
# 做法是临时 brew pin、结束解开；本来就 pin 着的不碰。
set -u
export PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
export NONINTERACTIVE=1 HOMEBREW_NO_ENV_HINTS=1 HOMEBREW_NO_COLOR=1 HOMEBREW_NO_AUTO_UPDATE=1
export HOMEBREW_CURL_RETRIES=3 SUDO_ASKPASS=/usr/bin/false
exec </dev/null

dir="$HOME/.cache/homelab"
log="$dir/brew-upgrade.log"
pinned_file="$dir/brew-upgrade.pinned"   # 本次临时 pin 的；playbook 的 always 也读它
export HOMEBREW_CURLRC="$dir/brew-upgrade.curlrc"
mkdir -p "$dir"
printf 'speed-limit = 50000\nspeed-time = 60\nconnect-timeout = 20\n' > "$HOMEBREW_CURLRC"

dry=""
if [ "${1:-}" = "--dry-run" ]; then
  dry="--dry-run"
  shift
fi

: > "$log"
say() { printf '%s\n' "$*" | tee -a "$log"; }
short() { sed 's#.*/##' | sed '/^$/d' | sort -u; }   # tap 的 formula 会带 user/tap/ 前缀
lines() { printf '%s\n' "$1" | sed '/^$/d'; }
joined() { lines "$1" | tr '\n' ' ' | sed 's/ $//'; }

say "== $(date '+%F %T') brew update"
brew update --quiet >>"$log" 2>&1 || say "WARN: brew update 失败，用现有索引继续"

# 要扣的 formula：参数 + omlx 的 python 依赖，只留本机装了的
holds=$(
  { for f in "$@"; do echo "$f"; done
    if brew list --formula omlx >/dev/null 2>&1; then
      brew deps --installed --formula omlx 2>/dev/null | grep '^python@'
    fi
  } | while read -r f; do
    brew list --formula "$f" >/dev/null 2>&1 && echo "$f"
  done | sort -u
)
already=$(brew list --pinned | short)
: > "$pinned_file"
lines "$holds" | while read -r f; do
  lines "$already" | grep -qxF "$f" && continue
  brew pin "$f" >>"$log" 2>&1 && echo "$f" >> "$pinned_file"
done
# shellcheck disable=SC2329  # 由下面的 trap 调用
unpin() {
  if [ -s "$pinned_file" ]; then xargs brew unpin < "$pinned_file" >>"$log" 2>&1; fi
  rm -f "$pinned_file"
}
trap unpin EXIT
held=$( { lines "$holds"; lines "$already"; } | short)

before=$(brew outdated --quiet 2>>"$log" | short)
say "== brew upgrade ${dry}"
brew upgrade ${dry:+"$dry"} >>"$log" 2>&1
rc=$?

# cask 每次升级都落一个带 com.apple.quarantine 的新二进制，经 SSH 启动会永远卡在 _dyld_start（ai-clis.yaml）
if [ -z "$dry" ]; then
  for c in codex antigravity-cli; do
    if [ -d "/opt/homebrew/Caskroom/$c" ]; then
      xattr -dr com.apple.quarantine "/opt/homebrew/Caskroom/$c" 2>/dev/null || true
    fi
  done
fi

after=$(brew outdated --quiet 2>>"$log" | short)
if [ -n "$dry" ]; then
  say "WOULD: $(joined "$(comm -23 <(lines "$before") <(lines "$held"))")"
  say "HELD: $(joined "$(comm -12 <(lines "$before") <(lines "$held"))")"
  left=""
else
  say "UPGRADED: $(joined "$(comm -23 <(lines "$before") <(lines "$after"))")"
  say "HELD: $(joined "$(comm -12 <(lines "$after") <(lines "$held"))")"
  left=$(comm -23 <(lines "$after") <(lines "$held"))
  say "LEFT: $(joined "$left")"
fi
say "BREW_RC: $rc"
say "LOG: $log"
status=0
if [ "$rc" -ne 0 ] || [ -n "$left" ]; then status=1; fi
exit "$status"
