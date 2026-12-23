#!/bin/sh
# 登录后确认 Tailscale 真的连上了，没连就连。由 LaunchAgent com.meirongdev.tailscale-autoconnect
# 在登录时跑一次；为什么需要它见 playbooks/tailscale-autoconnect.yaml 文件头。
# 只在登录时跑：平时手动 Disconnect 不会被它连回去，下次登录才会。

# 用 App 自带的 CLI：brew formula 的 tailscale 版本可能对不上。
TS=/Applications/Tailscale.app/Contents/MacOS/Tailscale
export TAILSCALE_BE_CLI=1

log() { echo "$(date '+%Y-%m-%dT%H:%M:%S%z') $*"; }

# 正常情况下 On Demand 几秒内自己就连上了，先让它来。
sleep 20

n=0
while [ "$n" -lt 60 ]; do
    n=$((n + 1))
    vpn=$(/usr/sbin/scutil --nc status Tailscale 2>/dev/null | head -1)
    case "$vpn" in
    Connected)
        # 隧道起了不等于连上 tailnet：手动断开过的话后端停在 Stopped。
        state=$("$TS" status --json 2>/dev/null | sed -n 's/.*"BackendState": "\([A-Za-z]*\)".*/\1/p' | head -1)
        case "$state" in
        Running)
            log "connected (attempt $n)"
            exit 0
            ;;
        Stopped)
            log "backend stopped, running tailscale up"
            "$TS" up --timeout 30s
            ;;
        NeedsLogin | NeedsMachineAuth)
            log "ERROR: $state, must be fixed by hand in the Tailscale app"
            exit 1
            ;;
        esac
        ;;
    Connecting) ;;
    *)
        log "vpn is '${vpn:-missing}', starting it"
        /usr/sbin/scutil --nc start Tailscale
        ;;
    esac
    sleep 5
done

log "ERROR: gave up after $n attempts (vpn='$vpn' backend='$state')"
exit 1
