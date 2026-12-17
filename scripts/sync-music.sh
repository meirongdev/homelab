#!/usr/bin/env bash
################################################################################
# sync-music.sh — 本机音乐入库流水线 + YouTube 搜索/下载 → 106 → Navidrome
#
# 流程与约定见 docs/guides/music-ingest.md。
# 1. YouTube 检索与下载（--yt-search / --yt-download）：yt-dlp 拉取原生 M4A + 嵌入封面
# 2. 完整性校验（--check）：FLAC 用 `flac -t`，其余音频用 `ffmpeg -v error -f null -`
# 3. 预处理提醒/转码：检测整轨 .cue 与 DSD（.dsf/.dff），支持 --transcode-dsd 转 FLAC
# 4. 打标签与去重：beets（MusicBrainz + fetchart/embedart + 本地 library.db 去重）
#    + 可选 Navidrome Subsonic search3 在线查重
# 5. 推送与复核（--push）：Homebrew rsync 3.x（--iconv=utf-8-mac,utf-8，--chmod=D755,F644）
#    推到 storage-106:/storage/music/，再跑 rsync -rcniO 校验内容一致，通过后清理本地暂存
# 6. 触发入库：如本机有 Vault token 或环境变量凭据，调 Subsonic startScan 并校验 search3；
#    否则依赖 Navidrome 的 P0 每小时增量扫描
################################################################################
set -euo pipefail

export COPYFILE_DISABLE=1

# ============================================================================
# 默认配置（可由 scripts/sync-music.conf 或 CLI 参数覆盖）
# ============================================================================
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="${SCRIPT_DIR}/sync-music.conf"

# 确保 Homebrew 工具在 PATH 前列（避免被 Python venv 里的旧 yt-dlp 或系统 openrsync 遮蔽）
export PATH="/opt/homebrew/bin:/usr/local/bin:${PATH}"

SOURCE_DIR="${HOME}/Downloads/music"
STATE_DIR="${MUSIC_STATE_DIR:-${HOME}/.local/share/music-sync}"
STAGED_DIR="${STATE_DIR}/staged"
BEETS_DB="${STATE_DIR}/beets-library.db"
BEETS_CONFIG="${STATE_DIR}/beets-config.yaml"
LOG_FILE="${STATE_DIR}/sync.log"
LOCK_FILE="${MUSIC_LOCK_FILE:-/tmp/music-sync.lock}"

REMOTE_HOST="${MUSIC_REMOTE_HOST:-100.110.27.111}"
REMOTE_USER="${MUSIC_REMOTE_USER:-mr}"
REMOTE_MUSIC_DIR="${MUSIC_REMOTE_DIR:-/storage/music}"
SSH_KEY="${MUSIC_SSH_KEY:-${HOME}/.ssh/vgio}"
RRSYNC_MODE=false

NAVIDROME_URL="${NAVIDROME_URL:-https://music.meirong.dev}"
VAULT_ADDR="${VAULT_ADDR:-https://vault.meirong.dev}"
VAULT_SECRET_PATH="${NAVIDROME_VAULT_PATH:-secret/homelab/media}"
export VAULT_ADDR

# 运行选项
MODE="check"          # check | push | yt-search | yt-download | scan | search-library | transcode-dsd | verify-only
DRY_RUN=false
AUTO_CONFIRM=false
CLEANUP=false
KEEP_STAGED=false
SKIP_BEETS=false
AS_IS=false
SINGLETON=false
ALLOW_CUE=false
VERBOSE=false
JSON_OUTPUT=false

# YouTube 参数
YT_QUERY=""
YT_TARGET=""
YT_LIMIT=5
YT_AUTO=false
YT_COOKIES_FROM_BROWSER="${YT_COOKIES_FROM_BROWSER:-}"
YT_SUBDIR="youtube"
ALSO_PUSH=false

# 可选元信息覆盖（给 --yt-download 用，避免频道名/MV 标题污染标签）
META_ARTIST=""
META_ALBUM_ARTIST=""
META_TITLE=""
META_ALBUM=""
META_YEAR=""
META_TRACK=""

LIB_QUERY=""
TIMEOUT=30
RSYNC_TIMEOUT=300

# ============================================================================
# 颜色与日志
# ============================================================================
if [[ -t 1 ]]; then
  RED='\033[0;31m'
  GREEN='\033[0;32m'
  YELLOW='\033[1;33m'
  BLUE='\033[0;34m'
  NC='\033[0m'
else
  RED='' GREEN='' YELLOW='' BLUE='' NC=''
fi

log()     { printf '%b\n' "${BLUE}[$(date '+%H:%M:%S')]${NC} $*" | tee -a "$LOG_FILE" 2>/dev/null || true; }
success() { printf '%b\n' "${GREEN}✅ $*${NC}" | tee -a "$LOG_FILE" 2>/dev/null || true; }
warn()    { printf '%b\n' "${YELLOW}⚠️  $*${NC}" | tee -a "$LOG_FILE" 2>/dev/null || true; }
error()   { printf '%b\n' "${RED}❌ $*${NC}" | tee -a "$LOG_FILE" 2>/dev/null || true; }

# ============================================================================
# 辅助函数
# ============================================================================
load_config() {
  # shellcheck source=/dev/null
  [[ -f "$CONFIG_FILE" ]] && source "$CONFIG_FILE"
  # 配置文件不在 git 里，缺失时必须返回 0，否则 set -e 下静默退出
  return 0
}

acquire_lock() {
  if [[ -f "$LOCK_FILE" ]]; then
    local pid
    pid=$(cat "$LOCK_FILE" 2>/dev/null || true)
    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
      error "另一个音乐同步进程 (PID $pid) 正在运行，退出"
      exit 1
    fi
    warn "发现过期锁文件，移除"
  fi
  printf '%s\n' "$$" > "$LOCK_FILE"
  trap 'rm -f "$LOCK_FILE"' EXIT
  trap 'rm -f "$LOCK_FILE"; exit 130' INT TERM
}

to_lower() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]'
}

TIMEOUT_BIN=""
init_timeout_bin() {
  if command -v timeout >/dev/null 2>&1; then
    TIMEOUT_BIN="timeout"
  elif command -v gtimeout >/dev/null 2>&1; then
    TIMEOUT_BIN="gtimeout"
  fi
}

run_with_timeout() {
  local secs="$1"
  shift
  if [[ -n "$TIMEOUT_BIN" ]]; then
    "$TIMEOUT_BIN" "$secs" "$@"
  else
    "$@"
  fi
}

# ============================================================================
# 工具定位（防 PATH 遮蔽）
# ============================================================================
RSYNC_BIN=""
YTDLP_BIN=""
BEET_BIN=""
BEET_PYTHON=""
FLAC_BIN=""
FFMPEG_BIN=""

find_rsync3() {
  local candidate ver
  for candidate in /opt/homebrew/bin/rsync /usr/local/bin/rsync "$(command -v rsync 2>/dev/null || true)"; do
    [[ -n "$candidate" && -x "$candidate" ]] || continue
    ver=$("$candidate" --version 2>/dev/null | head -n 1 || true)
    if [[ "$ver" == *openrsync* ]]; then
      continue
    fi
    if grep -Eq 'version (3\.[0-9]+|[4-9]\.[0-9]+)' <<< "$ver"; then
      RSYNC_BIN="$candidate"
      return 0
    fi
  done
  error "需要 Homebrew rsync 3.x（系统自带的 openrsync 不兼容）。请运行: brew install rsync"
  return 1
}

find_ytdlp() {
  if [[ -x /opt/homebrew/bin/yt-dlp ]]; then
    YTDLP_BIN="/opt/homebrew/bin/yt-dlp"
    return 0
  fi
  if command -v yt-dlp >/dev/null 2>&1; then
    YTDLP_BIN="$(command -v yt-dlp)"
    return 0
  fi
  error "未找到 yt-dlp。请运行: brew install yt-dlp"
  return 1
}

find_beets() {
  if [[ -x /opt/homebrew/bin/beet ]]; then
    BEET_BIN="/opt/homebrew/bin/beet"
  elif command -v beet >/dev/null 2>&1; then
    BEET_BIN="$(command -v beet)"
  else
    error "未找到 beets (beet)。请运行: brew install beets"
    return 1
  fi

  local candidate
  for candidate in /opt/homebrew/opt/beets/libexec/bin/python /usr/local/opt/beets/libexec/bin/python "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]] && "$candidate" -c "import mediafile" >/dev/null 2>&1; then
      BEET_PYTHON="$candidate"
      break
    fi
  done
  return 0
}

find_audio_tools() {
  if [[ -x /opt/homebrew/bin/flac ]]; then
    FLAC_BIN="/opt/homebrew/bin/flac"
  elif command -v flac >/dev/null 2>&1; then
    FLAC_BIN="$(command -v flac)"
  else
    error "未找到 flac。请运行: brew install flac"
    return 1
  fi

  if [[ -x /opt/homebrew/bin/ffmpeg ]]; then
    FFMPEG_BIN="/opt/homebrew/bin/ffmpeg"
  elif command -v ffmpeg >/dev/null 2>&1; then
    FFMPEG_BIN="$(command -v ffmpeg)"
  else
    error "未找到 ffmpeg。请运行: brew install ffmpeg"
    return 1
  fi
  return 0
}

# ============================================================================
# beets 配置生成
# ============================================================================
ensure_beets_config() {
  mkdir -p "$STAGED_DIR" "$(dirname "$BEETS_DB")" "$(dirname "$BEETS_CONFIG")"
  if [[ -f "$BEETS_CONFIG" ]]; then
    return 0
  fi
  cat > "$BEETS_CONFIG" <<EOF
directory: ${STAGED_DIR}
library: ${BEETS_DB}
plugins: musicbrainz fetchart embedart fromfilename

import:
  copy: yes
  move: no
  write: yes
  autotag: yes
  quiet_fallback: asis
  duplicate_action: skip
  timid: no

paths:
  default: \$albumartist/\$album%aunique{}%if{\$year, (\$year)}/%if{\$track,\$track }\${title}
  singleton: \$artist/Singles/\${title}
  comp: Various Artists/\$album%aunique{}%if{\$year, (\$year)}/%if{\$track,\$track }\${title}

fetchart:
  auto: yes
  minwidth: 300
  sources:
    - filesystem
    - coverart
    - itunes
    - amazon
    - albumart

embedart:
  auto: yes
  ifempty: yes

musicbrainz:
  searchlimit: 5
EOF
  log "已初始化 beets 配置: $BEETS_CONFIG"
}

# ============================================================================
# 音频格式与完整性校验（Step 1 & 2）
# ============================================================================
is_audio_file() {
  local fn ext
  fn=$(basename "$1")
  # 跳过 macOS 资源派生文件与隐藏文件
  [[ "$fn" == ._* || "$fn" == .* ]] && return 1
  ext=$(to_lower "${fn##*.}")
  case "$ext" in
    flac|m4a|mp3|opus|ogg|aac|alac|wav|aiff|aif|wv|ape|dsf|dff) return 0 ;;
    *) return 1 ;;
  esac
}

is_dsd_file() {
  local ext
  ext=$(to_lower "${1##*.}")
  [[ "$ext" == "dsf" || "$ext" == "dff" ]]
}

validate_audio_file() {
  local f="$1"
  local ext reason="" rc=0
  ext=$(to_lower "${f##*.}")
  if [[ "$ext" == "flac" ]]; then
    reason=$("$FLAC_BIN" -t -s "$f" 2>&1) || rc=$?
  else
    reason=$("$FFMPEG_BIN" -v error -nostdin -i "$f" -f null - 2>&1) || rc=$?
  fi
  if [[ $rc -ne 0 ]]; then
    printf '%s\n' "${reason:-解码失败 (exit $rc)}"
    return 1
  fi
  return 0
}

scan_audio_files() {
  local root="$1"
  [[ -d "$root" ]] || return 0
  find "$root" -type f ! -name '._*' ! -name '.DS_Store' 2>/dev/null | sort | while IFS= read -r f; do
    if is_audio_file "$f"; then
      printf '%s\n' "$f"
    fi
  done
}

scan_cue_files() {
  local root="$1"
  [[ -d "$root" ]] || return 0
  find "$root" -type f -iname '*.cue' ! -name '._*' 2>/dev/null | sort
}

# ============================================================================
# Navidrome Subsonic API（密钥只经环境变量进 Python，绝不进命令行 argv）
# ============================================================================
load_navidrome_creds() {
  if [[ -n "${NAVIDROME_USER:-}" && -n "${NAVIDROME_PASS:-}" ]]; then
    return 0
  fi
  if ! command -v vault >/dev/null 2>&1; then
    return 1
  fi
  if ! vault token lookup >/dev/null 2>&1; then
    return 1
  fi
  local u p
  u=$(vault kv get -field=nd_admin_user "$VAULT_SECRET_PATH" 2>/dev/null || true)
  p=$(vault kv get -field=nd_admin_password "$VAULT_SECRET_PATH" 2>/dev/null || true)
  if [[ -n "$u" && -n "$p" ]]; then
    export NAVIDROME_USER="$u"
    export NAVIDROME_PASS="$p"
    return 0
  fi
  return 1
}

# 用法: subsonic_call <endpoint> [key=val ...]
subsonic_call() {
  local endpoint="$1"
  shift
  load_navidrome_creds || return 2
  NAVIDROME_URL="$NAVIDROME_URL" python3 - "$endpoint" "$@" <<'PY'
import hashlib, json, os, secrets, sys, urllib.parse, urllib.request

endpoint = sys.argv[1]
extra = {}
for arg in sys.argv[2:]:
    k, _, v = arg.partition("=")
    if k:
        extra[k] = v

u = os.environ["NAVIDROME_USER"]
p = os.environ["NAVIDROME_PASS"]
base = os.environ["NAVIDROME_URL"].rstrip("/")
salt = secrets.token_hex(6)
token = hashlib.md5((p + salt).encode("utf-8")).hexdigest()
params = {
    "u": u,
    "t": token,
    "s": salt,
    "v": "1.16.1",
    "c": "homelab-sync-music",
    "f": "json",
    **extra,
}
url = f"{base}/rest/{endpoint}.view?{urllib.parse.urlencode(params)}"
# Cloudflare WAF 拦截默认 Python-urllib UA（403），显式带应用 UA
req = urllib.request.Request(url, headers={"User-Agent": "homelab-sync-music/1.0"})
with urllib.request.urlopen(req, timeout=20) as resp:
    body = resp.read().decode("utf-8")
data = json.loads(body)
sub = data.get("subsonic-response", {})
if sub.get("status") != "ok":
    err = sub.get("error", {})
    sys.stderr.write(f"Subsonic error {err.get('code')}: {err.get('message')}\n")
    sys.exit(1)
print(json.dumps(sub, ensure_ascii=False))
PY
}

navidrome_search_summary() {
  local query="$1"
  local resp="" rc=0
  resp=$(subsonic_call "search3" "query=$query" "artistCount=5" "albumCount=5" "songCount=10" 2>/dev/null) || rc=$?
  if [[ $rc -ne 0 ]]; then
    return "$rc"
  fi
  python3 - "$resp" <<'PY'
import json, sys
sub = json.loads(sys.argv[1])
sr = sub.get("searchResult3", {})
artists = sr.get("artist", []) or []
albums = sr.get("album", []) or []
songs = sr.get("song", []) or []
print(f"artists={len(artists)} albums={len(albums)} songs={len(songs)}")
for a in artists[:5]:
    print(f"  [歌手] {a.get('name')} (专辑数: {a.get('albumCount', 0)})")
for al in albums[:5]:
    print(f"  [专辑] {al.get('artist', '?')} - {al.get('name')} ({al.get('year', '?')})")
for s in songs[:10]:
    print(f"  [曲目] {s.get('artist', '?')} - {s.get('title')} [{s.get('album', '?')}] ({s.get('suffix', '?')})")
PY
}

trigger_navidrome_scan() {
  log "触发 Navidrome 增量扫描 (${NAVIDROME_URL})..."
  if ! load_navidrome_creds; then
    warn "未拿到 Navidrome 凭据（跑 \`just vault login\` 或设 NAVIDROME_USER/NAVIDROME_PASS 可立即触发扫描）"
    warn "若不手动触发，Navidrome 的 P0 定时扫描（@every 1h）会在一小时内自动入库。"
    return 2
  fi

  local rc=0
  subsonic_call "startScan" >/dev/null || rc=$?
  if [[ $rc -ne 0 ]]; then
    error "Navidrome startScan 调用失败"
    return 1
  fi

  local _ status_json scanning count
  for _ in 1 2 3 4 5 6 7 8 9 10 11 12; do
    status_json=$(subsonic_call "getScanStatus" 2>/dev/null || true)
    if [[ -n "$status_json" ]]; then
      scanning=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]).get("scanStatus",{}); print("true" if d.get("scanning") else "false")' "$status_json")
      count=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]).get("scanStatus",{}); print(d.get("count", 0))' "$status_json")
      if [[ "$scanning" == "false" ]]; then
        success "Navidrome 扫描完成（当前曲库共 ${count} 首）"
        return 0
      fi
    fi
    sleep 2
  done
  warn "Navidrome 扫描仍在后台进行中，稍后可在 ${NAVIDROME_URL} 查看"
  return 0
}

# ============================================================================
# 去重查询（beets library.db SQLite 精确匹配 + 可选 Navidrome）
# ============================================================================
# 输出固定 4 行（artist / album / title / year），避免 IFS=$'\t' 折叠连续空字段
read_audio_tags_lines() {
  local f="$1"
  if [[ -n "$BEET_PYTHON" ]]; then
    "$BEET_PYTHON" - "$f" <<'PY'
import sys, mediafile
def clean(val):
    return str(val or "").replace("\r", " ").replace("\n", " ").strip()
try:
    mf = mediafile.MediaFile(sys.argv[1])
    artist = clean(mf.artist or mf.albumartist)
    album = clean(mf.album)
    title = clean(mf.title)
    year = clean(mf.year)
    print(f"{artist}\n{album}\n{title}\n{year}")
except Exception:
    print("\n\n\n")
PY
  else
    printf '\n\n\n\n'
  fi
}

is_in_beets_db() {
  local artist="$1" title="$2"
  [[ -f "$BEETS_DB" && -n "$title" ]] || return 1
  python3 - "$BEETS_DB" "$artist" "$title" <<'PY'
import sqlite3, sys

db_path, artist, title = sys.argv[1:4]
conn = sqlite3.connect(db_path)
try:
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='items'")
    if not cur.fetchone():
        sys.exit(1)
    if artist:
        cur.execute(
            "SELECT 1 FROM items WHERE lower(trim(title)) = lower(trim(?)) "
            "AND (lower(trim(artist)) = lower(trim(?)) OR lower(trim(albumartist)) = lower(trim(?))) LIMIT 1",
            (title, artist, artist),
        )
    else:
        cur.execute(
            "SELECT 1 FROM items WHERE lower(trim(title)) = lower(trim(?)) LIMIT 1",
            (title,),
        )
    sys.exit(0 if cur.fetchone() else 1)
finally:
    conn.close()
PY
}

# ============================================================================
# 模式：--search-library
# ============================================================================
do_search_library() {
  local q="$1"
  [[ -n "$q" ]] || { error "请提供搜索关键词"; exit 1; }
  find_beets
  ensure_beets_config

  echo ""
  log "查询曲库: $q"
  echo "--- 本地 beets 去重库 ($BEETS_DB) ---"
  local local_hits
  # $artist/$title/$album/$year 是 beets 的模板占位符，由 beet 自身解析（非 shell 变量）
  # shellcheck disable=SC2016
  local_hits=$("$BEET_BIN" -c "$BEETS_CONFIG" ls -f '$artist - $title [$album ($year)]' "$q" 2>/dev/null || true)
  if [[ -n "$local_hits" ]]; then
    printf '%s\n' "$local_hits" | head -n 20
  else
    echo "  （无匹配）"
  fi

  echo "--- 在线 Navidrome ($NAVIDROME_URL) ---"
  if load_navidrome_creds; then
    navidrome_search_summary "$q" || warn "Navidrome 查询失败"
  else
    echo "  （跳过：未拿 Vault/环境变量凭据；跑 \`just vault login\` 后可实时查线上库）"
  fi
}

# ============================================================================
# 模式：--yt-search
# ============================================================================
do_yt_search() {
  local q="$1"
  [[ -n "$q" ]] || { error "请提供搜索词，例如: --yt-search \"周杰伦 晴天\""; exit 1; }
  find_ytdlp

  local raw_json
  raw_json=$("$YTDLP_BIN" "ytsearch${YT_LIMIT}:${q}" --dump-json --flat-playlist --no-warnings 2>/dev/null) || {
    error "yt-dlp 搜索失败"
    exit 1
  }

  if [[ "$JSON_OUTPUT" == true ]]; then
    python3 - "$raw_json" <<'PY'
import json, sys
items = []
for idx, line in enumerate(sys.argv[1].splitlines(), 1):
    line = line.strip()
    if not line:
        continue
    d = json.loads(line)
    vid = d.get("id", "")
    items.append({
        "index": idx,
        "id": vid,
        "title": d.get("title"),
        "channel": d.get("channel") or d.get("uploader"),
        "duration": d.get("duration"),
        "url": d.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else ""),
    })
print(json.dumps(items, ensure_ascii=False, indent=2))
PY
    return 0
  fi

  echo ""
  log "YouTube 搜索结果 (前 ${YT_LIMIT} 条): ${q}"
  echo "════════════════════════════════════════════════════════════════════"
  python3 - "$raw_json" <<'PY'
import json, sys

def fmt_dur(sec):
    if sec is None:
        return "?:??"
    sec = int(sec)
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

rows = [json.loads(ln) for ln in sys.argv[1].splitlines() if ln.strip()]
if not rows:
    print("  （未找到匹配视频）")
    sys.exit(0)
for idx, d in enumerate(rows, 1):
    vid = d.get("id", "")
    url = d.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
    ch = d.get("channel") or d.get("uploader") or "Unknown"
    dur = fmt_dur(d.get("duration"))
    title = d.get("title") or "Untitled"
    print(f"  [{idx}] ({dur}) {title}")
    print(f"      频道: {ch} | {url}")
PY
  echo "════════════════════════════════════════════════════════════════════"
  echo "下一步示例（确认编号后复制对应 URL）:"
  echo "  ./scripts/sync-music.sh --yt-download \"<URL>\" --artist \"<歌手>\" --title \"<歌名>\" --push --cleanup -y"
}

# ============================================================================
# 模式：--yt-download
# ============================================================================
apply_media_metadata() {
  local f="$1"
  [[ -n "$BEET_PYTHON" ]] || { warn "缺少 mediafile，跳过自定义标签写入"; return 0; }
  if [[ -z "$META_ARTIST" && -z "$META_ALBUM_ARTIST" && -z "$META_TITLE" && -z "$META_ALBUM" && -z "$META_YEAR" && -z "$META_TRACK" ]]; then
    return 0
  fi
  "$BEET_PYTHON" - "$f" "$META_ARTIST" "$META_ALBUM_ARTIST" "$META_TITLE" "$META_ALBUM" "$META_YEAR" "$META_TRACK" <<'PY'
import sys, mediafile

path, artist, albumartist, title, album, year, track = sys.argv[1:8]
mf = mediafile.MediaFile(path)
if artist:
    mf.artist = artist
    if not albumartist:
        mf.albumartist = artist
if albumartist:
    mf.albumartist = albumartist
if title:
    mf.title = title
if album:
    mf.album = album
if year:
    try:
        mf.year = int(year)
    except ValueError:
        pass
if track:
    try:
        mf.track = int(track)
    except ValueError:
        pass
mf.save()
PY
}

do_yt_download() {
  local target="$1"
  [[ -n "$target" ]] || { error "请提供 YouTube URL、视频 ID 或配合 --auto 传关键词"; exit 1; }
  find_ytdlp
  find_audio_tools
  find_beets

  local resolved="$target"
  if [[ "$target" != http://* && "$target" != https://* ]]; then
    if [[ "$target" =~ ^[A-Za-z0-9_-]{11}$ ]]; then
      resolved="https://www.youtube.com/watch?v=${target}"
    elif [[ "$YT_AUTO" == true ]]; then
      resolved="ytsearch1:${target}"
    else
      error "目标不是 URL 或 11 位视频 ID: $target（先跑 --yt-search 确认，或加 --auto 自动取第 1 条）"
      exit 1
    fi
  fi

  local out_dir="${SOURCE_DIR}"
  [[ -n "$YT_SUBDIR" ]] && out_dir="${SOURCE_DIR}/${YT_SUBDIR}"
  mkdir -p "$out_dir"

  log "从 YouTube 下载原生 M4A 音频 → ${out_dir}"
  local cmd=(
    "$YTDLP_BIN"
    -f "bestaudio[ext=m4a]/bestaudio"
    -x
    --audio-format m4a
    --audio-quality 0
    --add-metadata
    --embed-thumbnail
    --no-progress
    --print "after_move:filepath"
    -o "${out_dir}/%(title).120B [%(id)s].%(ext)s"
  )
  if [[ -n "$YT_COOKIES_FROM_BROWSER" ]]; then
    cmd+=(--cookies-from-browser "$YT_COOKIES_FROM_BROWSER")
  fi
  if [[ "$DRY_RUN" == true ]]; then
    cmd+=(--simulate)
  fi
  cmd+=("$resolved")

  local downloaded_list="" rc=0
  downloaded_list=$("${cmd[@]}") || rc=$?
  if [[ $rc -ne 0 ]]; then
    error "yt-dlp 下载失败 (exit $rc)"
    warn  "  若遇到 YouTube 人机校验或地区/年龄限制，可尝试加: --cookies-from-browser safari（或 chrome）"
    exit 1
  fi

  if [[ "$DRY_RUN" == true ]]; then
    success "dry-run 完成（未写入文件）"
    return 0
  fi

  local downloaded_files=()
  local line
  while IFS= read -r line; do
    [[ -n "$line" && -f "$line" ]] && downloaded_files+=("$line")
  done <<< "$downloaded_list"

  if [[ ${#downloaded_files[@]} -eq 0 ]]; then
    error "yt-dlp 未产出本地音频文件"
    exit 1
  fi

  local f vreason
  for f in "${downloaded_files[@]}"; do
    apply_media_metadata "$f"
    if ! vreason=$(validate_audio_file "$f"); then
      error "下载后校验失败 $(basename "$f"): $vreason"
      exit 1
    fi
    success "已下载并校验通过: $f"
  done

  if [[ "$ALSO_PUSH" == true ]]; then
    # 仅入库刚下载的这一批（避免误扫 SOURCE_DIR 里无关的旧下载）
    SOURCE_DIR="$out_dir"
    if [[ -z "$META_ALBUM" && ${#downloaded_files[@]} -eq 1 ]]; then
      SINGLETON=true
    fi
    do_check
    do_push
  else
    log "提示: 接下来可运行 \`./scripts/sync-music.sh --check --source \"$out_dir\"\` 查看并 \`--push\` 入库。"
  fi
}

# ============================================================================
# 模式：--transcode-dsd
# ============================================================================
do_transcode_dsd() {
  find_audio_tools
  local dsd_files=()
  local f
  while IFS= read -r f; do
    if is_dsd_file "$f"; then
      dsd_files+=("$f")
    fi
  done < <(scan_audio_files "$SOURCE_DIR")

  if [[ ${#dsd_files[@]} -eq 0 ]]; then
    success "未发现 DSD (.dsf/.dff) 文件"
    return 0
  fi

  log "发现 ${#dsd_files[@]} 个 DSD 文件，转为 24-bit / 88.2kHz FLAC..."
  local out vreason rc
  for f in "${dsd_files[@]}"; do
    out="${f%.*}.flac"
    if [[ -f "$out" ]]; then
      warn "目标已存在，跳过: $out"
      continue
    fi
    if [[ "$DRY_RUN" == true ]]; then
      echo "  [dry-run] $f -> $out"
      continue
    fi
    rc=0
    "$FFMPEG_BIN" -v error -nostdin -i "$f" -c:a flac -sample_fmt s32 -ar 88200 "$out" || rc=$?
    if [[ $rc -ne 0 ]]; then
      rm -f "$out"
      error "DSD 转码失败: $f"
      exit 1
    fi
    if ! vreason=$(validate_audio_file "$out"); then
      rm -f "$out"
      error "转码产物 FLAC 校验失败 ($out): $vreason"
      exit 1
    fi
    success "已转码并校验: $(basename "$out")"
  done
}

# ============================================================================
# 检查流程（--check）
# ============================================================================
CHECK_VALID=()
CHECK_CORRUPT=()
CHECK_CORRUPT_WHY=()
CHECK_DUPLICATES=()
CHECK_DSD=()
CHECK_CUES=()

do_check() {
  find_audio_tools
  find_beets
  ensure_beets_config

  if [[ ! -d "$SOURCE_DIR" ]]; then
    error "源目录不存在: $SOURCE_DIR"
    exit 1
  fi

  echo ""
  echo "╔════════════════════════════════════════════════════╗"
  echo "║       音乐入库流水线 — 检查模式                    ║"
  echo "╚════════════════════════════════════════════════════╝"
  echo ""

  CHECK_VALID=()
  CHECK_CORRUPT=()
  CHECK_CORRUPT_WHY=()
  CHECK_DUPLICATES=()
  CHECK_DSD=()
  CHECK_CUES=()

  local f
  while IFS= read -r f; do
    CHECK_CUES+=("$f")
  done < <(scan_cue_files "$SOURCE_DIR")

  if [[ ${#CHECK_CUES[@]} -gt 0 && "$ALLOW_CUE" == false ]]; then
    warn "发现 ${#CHECK_CUES[@]} 个 .cue 整轨索引文件："
    for f in "${CHECK_CUES[@]}"; do
      echo "    · $f"
    done
    warn "请先用 XLD 或 \`shnsplit\` 拆成分轨后再校验入库（或传 --allow-cue 放行）。"
  fi

  local all_files=()
  while IFS= read -r f; do
    all_files+=("$f")
  done < <(scan_audio_files "$SOURCE_DIR")

  local total=${#all_files[@]}
  log "扫描目录: $SOURCE_DIR（共 $total 个音频文件）"

  if [[ $total -eq 0 ]]; then
    warn "未找到支持的音频文件"
    return 0
  fi

  local vreason tags_block artist title
  for f in "${all_files[@]}"; do
    if is_dsd_file "$f"; then
      CHECK_DSD+=("$f")
    fi
    if ! vreason=$(validate_audio_file "$f"); then
      CHECK_CORRUPT+=("$f")
      CHECK_CORRUPT_WHY+=("$(basename "$f"): $vreason")
      continue
    fi
    tags_block=$(read_audio_tags_lines "$f")
    {
      IFS= read -r artist || true
      IFS= read -r _ || true
      IFS= read -r title || true
      IFS= read -r _ || true
    } <<< "$tags_block"
    if [[ -z "$title" ]]; then
      title=$(basename "${f%.*}")
    fi
    if is_in_beets_db "$artist" "$title"; then
      CHECK_DUPLICATES+=("$f (${artist:-Unknown} - $title)")
    else
      CHECK_VALID+=("$f")
    fi
  done

  echo ""
  echo "════════════════════════════════════════════════════"
  echo "  检查结果"
  echo "════════════════════════════════════════════════════"
  echo "  音频文件总计:   $total"
  echo "  📤 待入库有效:  ${#CHECK_VALID[@]}"
  echo "  🔁 本地库已存在: ${#CHECK_DUPLICATES[@]}"
  echo "  ❌ 损坏/截断:   ${#CHECK_CORRUPT[@]}"
  echo "  💿 DSD 文件:    ${#CHECK_DSD[@]}"
  echo "  📄 CUE 索引:    ${#CHECK_CUES[@]}"
  echo ""

  if [[ ${#CHECK_CORRUPT_WHY[@]} -gt 0 ]]; then
    echo "--- 完整性校验失败（已跳过）---"
    for f in "${CHECK_CORRUPT_WHY[@]}"; do
      echo "  $f"
    done
    echo ""
  fi

  if [[ ${#CHECK_DSD[@]} -gt 0 ]]; then
    warn "发现 DSD 文件，若目标客户端不支持原生 DSD，请先跑 \`--transcode-dsd\` 转成 FLAC。"
  fi

  if [[ "$VERBOSE" == true && ${#CHECK_VALID[@]} -gt 0 ]]; then
    echo "--- 待入库列表 ---"
    for f in "${CHECK_VALID[@]}"; do
      echo "  $f"
    done
    echo ""
  fi

  if [[ ${#CHECK_DUPLICATES[@]} -gt 0 ]]; then
    echo "--- beets 本地去重库已存在（默认跳过）---"
    for f in "${CHECK_DUPLICATES[@]}"; do
      echo "  $f"
    done
    echo ""
  fi
}

# ============================================================================
# beets 整理 + rsync 推送 + 校验（Step 3–6）
# ============================================================================
run_beets_stage() {
  local mode_flags=()
  [[ "$AUTO_CONFIRM" == true ]] && mode_flags+=(-q)
  [[ "$AS_IS" == true ]] && mode_flags+=(-A)

  if [[ "$SINGLETON" == true ]]; then
    local f
    for f in "${CHECK_VALID[@]}"; do
      log "beets 单曲导入: $(basename "$f")"
      "$BEET_BIN" -c "$BEETS_CONFIG" import "${mode_flags[@]}" -s "$f"
    done
    return 0
  fi

  # 区分「子目录专辑」和「顶层散落单曲」，防止把多首散落单曲拼成同一张假专辑
  local dirs_seen="" f dir tags_block album
  local top_files=()
  local album_dirs=()

  for f in "${CHECK_VALID[@]}"; do
    dir=$(dirname "$f")
    if [[ "$dir" == "$SOURCE_DIR" ]]; then
      top_files+=("$f")
    else
      case $'\n'"$dirs_seen"$'\n' in
        *$'\n'"$dir"$'\n'*) ;;
        *) dirs_seen="${dirs_seen}"$'\n'"${dir}"; album_dirs+=("$dir") ;;
      esac
    fi
  done

  for dir in "${album_dirs[@]}"; do
    log "beets 专辑目录导入: $dir"
    "$BEET_BIN" -c "$BEETS_CONFIG" import "${mode_flags[@]}" "$dir"
  done

  for f in "${top_files[@]}"; do
    tags_block=$(read_audio_tags_lines "$f")
    {
      IFS= read -r _ || true
      IFS= read -r album || true
      IFS= read -r _ || true
      IFS= read -r _ || true
    } <<< "$tags_block"
    if [[ -n "$album" ]]; then
      log "beets 单文件专辑导入: $(basename "$f") [$album]"
      "$BEET_BIN" -c "$BEETS_CONFIG" import "${mode_flags[@]}" "$f"
    else
      log "beets 单曲导入: $(basename "$f")"
      "$BEET_BIN" -c "$BEETS_CONFIG" import "${mode_flags[@]}" -s "$f"
    fi
  done
}

remote_destination() {
  if [[ "$RRSYNC_MODE" == true ]]; then
    printf '%s@%s:.' "$REMOTE_USER" "$REMOTE_HOST"
  else
    printf '%s@%s:%s/' "$REMOTE_USER" "$REMOTE_HOST" "${REMOTE_MUSIC_DIR%/}"
  fi
}

verify_rsync_checksums() {
  local local_dir="$1"
  local dest="$2"
  local ssh_cmd="ssh -i ${SSH_KEY} -o BatchMode=yes -o ConnectTimeout=${TIMEOUT}"
  local diff_out="" rc=0

  log "复核远端文件校验和（rsync -rcniO）..."
  diff_out=$(run_with_timeout "$RSYNC_TIMEOUT" "$RSYNC_BIN" -rcniO \
    --iconv=utf-8-mac,utf-8 \
    --exclude='._*' --exclude='.DS_Store' \
    -e "$ssh_cmd" \
    "${local_dir%/}/" "$dest") || rc=$?

  if [[ $rc -ne 0 ]]; then
    error "rsync 复核命令失败 (exit $rc)"
    return 1
  fi

  # 只保留真实文件缺失/校验差异或目录缺失（忽略纯属性 .d 行）
  local real_diffs=""
  real_diffs=$(printf '%s\n' "$diff_out" | grep -E '^(<|>|c|h|\*|\.f)' || true)
  if [[ -n "$real_diffs" ]]; then
    error "复核发现本地与 106 远端存在差异:"
    printf '%s\n' "$real_diffs"
    return 1
  fi

  success "复核通过：106 上全部文件的校验和与本地一致"
  return 0
}

do_verify_only() {
  find_rsync3
  local check_dir="$STAGED_DIR"
  if [[ "$SKIP_BEETS" == true ]]; then
    check_dir="$SOURCE_DIR"
  fi
  if [[ ! -d "$check_dir" ]] || [[ -z "$(scan_audio_files "$check_dir")" ]]; then
    error "待复核目录为空: $check_dir（若需按源目录直接复核，可加 --skip-beets）"
    exit 1
  fi
  local dest
  dest=$(remote_destination)
  verify_rsync_checksums "$check_dir" "$dest"
}

do_push() {
  find_rsync3

  if [[ ${#CHECK_CUES[@]} -gt 0 && "$ALLOW_CUE" == false ]]; then
    error "存在未拆分 .cue 文件，拒绝推送（先拆分，或加 --allow-cue）"
    exit 1
  fi
  if [[ ${#CHECK_CORRUPT[@]} -gt 0 ]]; then
    error "存在 ${#CHECK_CORRUPT[@]} 个损坏音频文件，请先处理或移出源目录"
    exit 1
  fi

  local push_from="$STAGED_DIR"
  if [[ "$SKIP_BEETS" == true ]]; then
    push_from="$SOURCE_DIR"
    if [[ ${#CHECK_VALID[@]} -eq 0 ]]; then
      success "没有待推送的新音频"
      return 0
    fi
  else
    if [[ ${#CHECK_VALID[@]} -gt 0 ]]; then
      if [[ "$DRY_RUN" == true ]]; then
        log "[dry-run] 将调用 beets 整理 ${#CHECK_VALID[@]} 个文件到 $STAGED_DIR"
      else
        run_beets_stage
      fi
    fi
  fi

  local staged_files=()
  local f
  while IFS= read -r f; do
    staged_files+=("$f")
  done < <(scan_audio_files "$push_from")

  if [[ "$DRY_RUN" == true && "$SKIP_BEETS" == false ]]; then
    log "[dry-run] 模拟完成（未修改 beets 库，也未推到 106）"
    return 0
  fi

  if [[ ${#staged_files[@]} -eq 0 ]]; then
    success "没有新文件待推送（可能已全部在 beets 去重库中）"
    return 0
  fi

  local dest ssh_cmd
  dest=$(remote_destination)
  ssh_cmd="ssh -i ${SSH_KEY} -o BatchMode=yes -o ConnectTimeout=${TIMEOUT}"

  echo ""
  warn "即将推送 ${#staged_files[@]} 个音频文件 → ${dest}"
  for f in "${staged_files[@]}"; do
    echo "    · ${f#"${push_from%/}"/}"
  done
  echo ""

  if [[ "$DRY_RUN" == false && "$AUTO_CONFIRM" == false ]]; then
    local reply=""
    read -r -p "确认推送到 106? (y/N): " reply
    echo
    if [[ ! "$reply" =~ ^[Yy]$ ]]; then
      warn "已取消推送（已整理的文件保留在 ${push_from}）"
      return 0
    fi
  fi

  local rsync_flags=(-rlptvO "--iconv=utf-8-mac,utf-8" "--chmod=D755,F644" --exclude='._*' --exclude='.DS_Store')
  [[ "$DRY_RUN" == true ]] && rsync_flags+=(--dry-run)

  log "推送音频文件到 ${REMOTE_HOST}..."
  local rc=0
  run_with_timeout "$RSYNC_TIMEOUT" "$RSYNC_BIN" "${rsync_flags[@]}" -e "$ssh_cmd" "${push_from%/}/" "$dest" || rc=$?
  if [[ $rc -ne 0 ]]; then
    error "rsync 推送失败 (exit $rc)"
    exit 1
  fi

  if [[ "$DRY_RUN" == true ]]; then
    success "dry-run 推送预览完成"
    return 0
  fi

  if ! verify_rsync_checksums "$push_from" "$dest"; then
    error "校验和复核失败，保留本地文件以便重试"
    exit 1
  fi

  # 先采集代表曲目标签，免得 --cleanup 删掉源文件后再读不到
  local verify_q=""
  if [[ ${#CHECK_VALID[@]} -gt 0 ]]; then
    local sample_tags s_artist s_album s_title
    sample_tags=$(read_audio_tags_lines "${CHECK_VALID[0]}")
    {
      IFS= read -r s_artist || true
      IFS= read -r s_album || true
      IFS= read -r s_title || true
      IFS= read -r _ || true
    } <<< "$sample_tags"
    verify_q="${s_title:-${s_album:-${s_artist}}}"
  fi

  # D2：本机只留 beets 去重库（beets-library.db），推送复核通过后清理本地音频暂存
  if [[ "$SKIP_BEETS" == false && "$KEEP_STAGED" == false ]]; then
    log "清理本地 staging 目录（保留 beets 去重库 ${BEETS_DB}）..."
    rm -rf "${STAGED_DIR:?}"/*
  fi

  if [[ "$CLEANUP" == true ]]; then
    log "清理源目录已推送文件 (--cleanup)..."
    for f in "${CHECK_VALID[@]}"; do
      [[ -f "$f" ]] && rm -f "$f"
    done
    # 清理空子目录
    find "$SOURCE_DIR" -mindepth 1 -type d -empty -delete 2>/dev/null || true
  fi

  local scan_rc=0
  trigger_navidrome_scan || scan_rc=$?
  if [[ $scan_rc -eq 1 ]]; then
    warn "Navidrome 扫描触发失败，一小时内由 P0 定时扫描自动补全"
  elif [[ $scan_rc -eq 0 && -n "$verify_q" ]]; then
    # 按入库曲目标签在 Navidrome search3 验证是否已可检索（plan Step 6 判据）
    log "在 Navidrome 校验入库检索 (search3: ${verify_q})..."
    local search_out=""
    search_out=$(navidrome_search_summary "$verify_q" || true)
    if grep -qE '\[(曲目|专辑)\]' <<< "$search_out"; then
      success "Navidrome search3 已可搜到新入库曲目"
    else
      warn "Navidrome search3 暂未搜到「${verify_q}」（可能元数据被 beets 改写，可用 --search-library 核对）"
    fi
  fi
}

# ============================================================================
# CLI 参数解析
# ============================================================================
usage() {
  cat << EOF
使用方法: $(basename "$0") [模式] [选项]

模式:
  --check                   校验本地音频 + 去重检查（默认，不推送）
  --push                    校验 + beets 打标签整理 + rsync 推 106 + checksum 复核 + 触发扫描
  --yt-search QUERY         在 YouTube 搜索音乐并列出候选（编号/时长/频道/URL）
  --yt-download TARGET      下载 YouTube 音频（原生 M4A + 嵌入封面；可配 --push 直接入库）
  --scan                    立即触发 Navidrome Subsonic 扫描并等待完成
  --search-library QUERY    在本地 beets 库与线上 Navidrome 搜索曲目
  --transcode-dsd           将源目录内的 .dsf/.dff 转为 24-bit/88.2kHz FLAC 并校验
  --verify-only             仅用 rsync -rcniO 复核暂存目录与 106 的差异

选项:
  --source DIR              本地源目录（默认: ~/Downloads/music）
  --yt-subdir DIR           --yt-download 落盘在 source 下的子目录（默认: youtube；传 "" 落到 source 根）
  --limit N                 --yt-search 返回条数（默认: 5）
  --auto                    --yt-download 时允许传关键词自动取第 1 条（默认必须确认 URL/ID）
  --cookies-from-browser B  传给 yt-dlp（如 safari / chrome，遇 YouTube 风控时使用）
  --artist NAME             覆盖下载/入库曲目的 Artist 标签
  --album-artist NAME       覆盖 Album Artist 标签（默认同 --artist）
  --title NAME              覆盖 Title 标签
  --album NAME              覆盖 Album 标签（不传则按单曲 Singles 导入）
  --year YYYY               覆盖 Year 标签
  --track N                 覆盖 Track 编号
  --singleton               强制按单曲（Artist/Singles/Title）导入
  --as-is                   beets 跳过 MusicBrainz 匹配，保留现有标签
  --skip-beets              跳过 beets，直接按当前目录结构推到 106
  --cleanup                 推送并复核通过后删除源目录的已入库音频
  --keep-staged             推送后保留 ~/.local/share/music-sync/staged（默认清理）
  --allow-cue               即使发现 .cue 整轨文件也继续
  --rrsync                  使用 P2 受限 key 语义（远端目标写相对路径 . 而非 /storage/music）
  --ssh-key PATH            SSH 私钥路径（默认: ~/.ssh/vgio）
  --remote-host HOST        存储主机（默认: 100.110.27.111）
  --remote-dir PATH         远端目标目录（默认: /storage/music）
  --dry-run                 模拟运行
  -y, --yes                 跳过交互确认（beets 静默模式 + 免确认推送）
  --json                    --yt-search 输出 JSON
  --verbose                 显示待入库文件清单
  -h, --help                显示帮助

示例:
  $(basename "$0") --yt-search "周杰伦 晴天 topic"
  $(basename "$0") --yt-download "https://www.youtube.com/watch?v=3-DteAHyRnI" \\
    --artist "周杰伦" --title "晴天" --album "叶惠美" --year 2003 --push --cleanup -y
  $(basename "$0") --check
  $(basename "$0") --push --cleanup
EOF
  exit 0
}

parse_args() {
  local want_push=false
  local explicit_mode=""
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --check)           explicit_mode="check"; shift ;;
      --push)            want_push=true; shift ;;
      --yt-search)       explicit_mode="yt-search"; YT_QUERY="${2:-}"; shift 2 ;;
      --yt-download)     explicit_mode="yt-download"; YT_TARGET="${2:-}"; shift 2 ;;
      --scan)            explicit_mode="scan"; shift ;;
      --search-library)  explicit_mode="search-library"; LIB_QUERY="${2:-}"; shift 2 ;;
      --transcode-dsd)   explicit_mode="transcode-dsd"; shift ;;
      --verify-only)     explicit_mode="verify-only"; shift ;;
      --source)          SOURCE_DIR="${2:-}"; shift 2 ;;
      --yt-subdir)       YT_SUBDIR="${2:-}"; shift 2 ;;
      --limit)           YT_LIMIT="${2:-5}"; shift 2 ;;
      --auto)            YT_AUTO=true; shift ;;
      --cookies-from-browser) YT_COOKIES_FROM_BROWSER="${2:-}"; shift 2 ;;
      --artist)          META_ARTIST="${2:-}"; shift 2 ;;
      --album-artist)    META_ALBUM_ARTIST="${2:-}"; shift 2 ;;
      --title)           META_TITLE="${2:-}"; shift 2 ;;
      --album)           META_ALBUM="${2:-}"; shift 2 ;;
      --year)            META_YEAR="${2:-}"; shift 2 ;;
      --track)           META_TRACK="${2:-}"; shift 2 ;;
      --singleton)       SINGLETON=true; shift ;;
      --as-is)           AS_IS=true; shift ;;
      --skip-beets)      SKIP_BEETS=true; shift ;;
      --cleanup)         CLEANUP=true; shift ;;
      --keep-staged)     KEEP_STAGED=true; shift ;;
      --allow-cue)       ALLOW_CUE=true; shift ;;
      --rrsync)          RRSYNC_MODE=true; shift ;;
      --ssh-key)         SSH_KEY="${2:-}"; shift 2 ;;
      --remote-host)     REMOTE_HOST="${2:-}"; shift 2 ;;
      --remote-dir)      REMOTE_MUSIC_DIR="${2:-}"; shift 2 ;;
      --dry-run)         DRY_RUN=true; shift ;;
      -y|--yes)          AUTO_CONFIRM=true; shift ;;
      --json)            JSON_OUTPUT=true; shift ;;
      --verbose)         VERBOSE=true; shift ;;
      -h|--help)         usage ;;
      *)                 error "未知选项: $1"; usage ;;
    esac
  done
  if [[ "$explicit_mode" == "yt-download" ]]; then
    MODE="yt-download"
    ALSO_PUSH="$want_push"
  elif [[ -n "$explicit_mode" ]]; then
    MODE="$explicit_mode"
  elif [[ "$want_push" == true ]]; then
    MODE="push"
  fi
}

main() {
  parse_args "$@"
  load_config

  mkdir -p "$STATE_DIR" "$(dirname "$LOG_FILE")"
  init_timeout_bin
  acquire_lock

  case "$MODE" in
    yt-search)
      do_yt_search "$YT_QUERY"
      ;;
    yt-download)
      do_yt_download "$YT_TARGET"
      ;;
    scan)
      trigger_navidrome_scan
      ;;
    search-library)
      do_search_library "$LIB_QUERY"
      ;;
    transcode-dsd)
      do_transcode_dsd
      ;;
    verify-only)
      do_verify_only
      ;;
    check)
      do_check
      ;;
    push)
      do_check
      do_push
      ;;
    *)
      error "未知模式: $MODE"
      exit 1
      ;;
  esac
}

main "$@"
