"""YouTube search/download, M4A verification, beets tagging, and atomic NFS library writes."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import parse_qs, quote_plus, urlparse

import yaml
from mediafile import MediaFile

LOGGER = logging.getLogger(__name__)

_AUDIO_EXTS = {".m4a", ".mp3", ".flac", ".ogg", ".opus", ".aac", ".wav", ".alac"}
_NOISE_PATTERNS = (
    r"\[(?:official\s*(?:music\s*)?(?:video|audio|lyric(?:s)?\s*video|hd|4k|mv)|mv|m/v|lyrics?|audio|hd|4k|eng\s*sub|中文字幕|live|topic)\]",
    r"\((?:official\s*(?:music\s*)?(?:video|audio|lyric(?:s)?\s*video|hd|4k|mv)|mv|m/v|lyrics?|audio|live\s*ver\.?|hd|4k)\)",
    r"\s*[-|｜]\s*topic$",
)
_UNSAFE_PATH_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

# yt-dlp download attempts per track. A googlevideo 403 ("unable to download video data") is usually a
# stale or rejected media URL; re-running yt-dlp re-extracts a fresh URL, so one retry clears most of them.
# The URL is bound to the extracting IP: retry from the same egress, never hand it to another host.
_DOWNLOAD_ATTEMPTS = 2
_ERROR_SUMMARY_LIMIT = 300


class MediaError(RuntimeError):
    """Raised when search, download, audio verification, or atomic write fails."""


def ytdlp_error_summary(output: str, *, limit: int = _ERROR_SUMMARY_LIMIT) -> str:
    """Return yt-dlp's ERROR lines (else the output tail) for logs and chat replies.

    The head of stderr is often progress or warning noise; the actionable line is the trailing ERROR.
    """
    text = (output or "").strip()
    if not text:
        return "yt-dlp failed"
    errors = [line.strip() for line in text.splitlines() if line.strip().startswith("ERROR:")]
    summary = " | ".join(errors) if errors else text[-limit:]
    return summary[:limit]


def is_retryable_download_error(output: str) -> bool:
    """True for googlevideo HTTP 403s, which a fresh yt-dlp extraction usually clears."""
    return "HTTP Error 403" in (output or "")


@dataclass(frozen=True)
class Candidate:
    """YouTube track or playlist search result."""

    video_id: str
    title: str
    channel: str
    url: str
    duration_sec: int | None = None
    kind: str = "track"  # "track" | "album"
    track_count: int | None = None

    @property
    def duration_text(self) -> str:
        """Human-friendly duration label for Telegram buttons."""
        if self.duration_sec is None or self.duration_sec <= 0:
            return "--:--"
        minutes, seconds = divmod(int(self.duration_sec), 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            return f"{hours}:{minutes:02d}:{seconds:02d}"
        return f"{minutes}:{seconds:02d}"


@dataclass(frozen=True)
class ImportedTrack:
    """Completed track written (or already present) under MUSIC_DIR."""

    video_id: str
    artist: str
    album: str
    title: str
    rel_path: str
    size_bytes: int
    skipped_existing: bool = False


@dataclass(frozen=True)
class UrlTarget:
    """Parsed YouTube/YouTube Music URL target."""

    url: str
    has_video: bool
    has_playlist: bool
    video_id: str = ""
    playlist_id: str = ""


def detect_youtube_url(text: str) -> UrlTarget | None:
    """Return parsed UrlTarget if text contains a YouTube URL."""
    match = re.search(r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/\S+", text.strip())
    if not match:
        return None
    raw_url = match.group(0).rstrip(".,!?)]}>\"'")
    parsed = urlparse(raw_url)
    qs = parse_qs(parsed.query)
    playlist_id = (qs.get("list") or [""])[0]
    if "youtu.be" in parsed.netloc:
        video_id = parsed.path.lstrip("/").split("/")[0]
    else:
        video_id = (qs.get("v") or [""])[0]
    return UrlTarget(
        url=raw_url,
        has_video=bool(video_id) or ("/watch" not in parsed.path and "/playlist" not in parsed.path and not playlist_id),
        has_playlist=bool(playlist_id) or "/playlist" in parsed.path,
        video_id=video_id,
        playlist_id=playlist_id,
    )


def sanitize_filename(name: str, fallback: str = "Unknown") -> str:
    """Clean characters unsafe for NFS/macOS/SMB filesystems without flattening Unicode."""
    cleaned = _UNSAFE_PATH_CHARS_RE.sub("_", name).strip(" .")
    return cleaned or fallback


def clean_youtube_metadata(
    raw_title: str,
    uploader: str = "",
    *,
    artist_hint: str = "",
    album_hint: str = "",
) -> tuple[str, str, str]:
    """Derive cleaned (artist, title, album) from noisy YouTube title/uploader fields."""
    clean_uploader = re.sub(r"\s*-\s*Topic$", "", uploader or "", flags=re.IGNORECASE).strip()
    title = raw_title or "Unknown Title"
    for pattern in _NOISE_PATTERNS:
        title = re.sub(pattern, "", title, flags=re.IGNORECASE)
    title = re.sub(r"\s+", " ", title).strip(" -|｜")

    artist = artist_hint.strip()
    if not artist and " - " in title:
        left, right = title.split(" - ", 1)
        if left.strip() and right.strip():
            artist = left.strip()
            title = right.strip()
    if not artist:
        artist = clean_uploader or "Unknown Artist"

    album = album_hint.strip() or title
    return artist, title or raw_title, album


class LibraryIndex:
    """SQLite index on local-path PVC (/data) tracking downloaded video IDs."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS downloads (
                    video_id TEXT PRIMARY KEY,
                    artist TEXT NOT NULL,
                    album TEXT NOT NULL,
                    title TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )

    def find_existing(self, video_id: str, music_dir: Path) -> str | None:
        """Return relative library path only if record exists AND file is still on disk."""
        if not video_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT rel_path FROM downloads WHERE video_id = ?",
                (video_id,),
            ).fetchone()
            if not row:
                return None
            rel_path = str(row[0])
            if (music_dir / rel_path).exists():
                return rel_path
            conn.execute("DELETE FROM downloads WHERE video_id = ?", (video_id,))
            return None

    def record(self, item: ImportedTrack) -> None:
        """Insert or update a downloaded track record."""
        if not item.video_id:
            return
        ext = Path(item.rel_path).suffix.lstrip(".").lower() or "m4a"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO downloads (video_id, artist, album, title, rel_path, ext, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id) DO UPDATE SET
                    artist = excluded.artist,
                    album = excluded.album,
                    title = excluded.title,
                    rel_path = excluded.rel_path,
                    ext = excluded.ext,
                    size_bytes = excluded.size_bytes,
                    created_at = excluded.created_at
                """,
                (
                    item.video_id,
                    item.artist,
                    item.album,
                    item.title,
                    item.rel_path,
                    ext,
                    int(item.size_bytes),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )

    def stats(self) -> tuple[int, int]:
        """Return (track_count, total_size_bytes) stored in the index."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM downloads").fetchone()
            return int(row[0]), int(row[1])


def atomic_copy_to_library(src: Path, dest: Path, *, overwrite: bool = False) -> bool:
    """Copy a verified staged audio file to NFS dest atomically (.part -> os.replace).

    Returns True if copied, False if skipped because dest already exists and overwrite is False.
    """
    if dest.exists() and not overwrite:
        return False

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.parent / f".{dest.name}.part.{os.getpid()}.{uuid.uuid4().hex[:6]}"
    try:
        with src.open("rb") as rf, part.open("wb") as wf:
            shutil.copyfileobj(rf, wf, length=1024 * 1024)
            wf.flush()
            os.fsync(wf.fileno())
        os.chmod(part, 0o644)
        os.replace(part, dest)
        return True
    finally:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass


def build_beets_config(*, beets_library: Path, staged_dir: Path, fetch_art: bool = True) -> dict[str, Any]:
    """Build non-interactive beets config matching Homelab M4A layout and SQLite local-path rules."""
    plugins = ["scrub"]
    if fetch_art:
        plugins = ["fetchart", "embedart", "scrub"]
    return {
        "directory": str(staged_dir),
        "library": str(beets_library),
        "plugins": plugins,
        "asciify_paths": False,
        "per_disc_numbering": True,
        "threaded": False,
        "timeout": 15.0,
        "import": {
            "write": True,
            "copy": False,
            "move": True,
            "autotag": True,
            "quiet": True,
            "quiet_fallback": "asis",
            "incremental": False,
            "duplicate_action": "keep",
            "timid": False,
        },
        "match": {
            "strong_rec_thresh": 0.15,
            "medium_rec_thresh": 0.25,
        },
        "fetchart": {
            "auto": True,
            "minwidth": 300,
            "sources": ["filesystem", "coverart", "itunes", "albumart"],
        },
        "embedart": {
            "auto": True,
            "ifempty": True,
        },
        "scrub": {
            "auto": True,
        },
        "paths": {
            "default": "$albumartist/$album%aunique{}%if{$year, ($year)}/%if{$track,$track }${title}",
            "singleton": "$artist/Singles/${title}",
            "comp": "Compilations/$album%aunique{}%if{$year, ($year)}/%if{$track,$track }${title}",
        },
    }


def parse_yt_search_payload(payload: dict[str, Any], *, kind: str) -> list[Candidate]:
    """Extract clean Candidate records from yt-dlp --dump-single-json output."""
    entries = payload.get("entries") or []
    results: list[Candidate] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        vid = str(entry.get("id") or "").strip()
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        url = str(entry.get("webpage_url") or entry.get("url") or "").strip()
        if kind == "album":
            if vid and ("list=" not in url):
                if vid.startswith(("PL", "OLAK", "RDCL", "UU")):
                    url = f"https://www.youtube.com/playlist?list={vid}"
            if "list=" not in url:
                continue
        else:
            if not url.startswith("http"):
                if not vid:
                    continue
                url = f"https://www.youtube.com/watch?v={vid}"
        channel = str(entry.get("channel") or entry.get("uploader") or "YouTube").strip()
        duration = entry.get("duration")
        track_count = entry.get("playlist_count")
        results.append(
            Candidate(
                video_id=vid or url,
                title=title,
                channel=channel,
                url=url,
                duration_sec=int(duration) if isinstance(duration, (int, float)) else None,
                kind=kind,
                track_count=int(track_count) if isinstance(track_count, int) else None,
            )
        )
    return results


class MediaPipeline:
    """End-to-end YouTube search, M4A download, integrity verify, beets organize, and NFS copy."""

    def __init__(
        self,
        *,
        music_dir: Path,
        data_dir: Path,
        work_dir: Path,
        cookies_file: Path | None = None,
    ) -> None:
        self.music_dir = music_dir
        self.data_dir = data_dir
        self.work_dir = work_dir
        self.cookies_file = cookies_file
        self.index = LibraryIndex(data_dir / "music-bot.db")
        self.beets_library = data_dir / "beets-library.db"

    def _subproc_env(self, job_dir: Path) -> dict[str, str]:
        env = dict(os.environ)
        for sub in ("home", "xdg-config", "xdg-cache", "beets"):
            (job_dir / sub).mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(job_dir / "home")
        env["XDG_CONFIG_HOME"] = str(job_dir / "xdg-config")
        env["XDG_CACHE_HOME"] = str(job_dir / "xdg-cache")
        env["BEETSDIR"] = str(job_dir / "beets")
        return env

    def _ytdlp_base_args(self) -> list[str]:
        args = ["yt-dlp", "--no-warnings", "--ignore-config"]
        if self.cookies_file and self.cookies_file.is_file():
            args.extend(["--cookies", str(self.cookies_file)])
        return args

    def _run_download(self, cmd: list[str], *, env: dict[str, str], dl_dir: Path, partial_glob: str, video_ref: str) -> None:
        """Run one yt-dlp download, re-running once on HTTP 403; raise MediaError with the ERROR summary.

        Partial files matching partial_glob are removed before the retry: the fresh extraction may pick
        a different format, and resuming its .part from another format would corrupt the audio.
        """
        for attempt in range(1, _DOWNLOAD_ATTEMPTS + 1):
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=300, check=False)
            if proc.returncode == 0:
                if attempt > 1:
                    LOGGER.info("yt-dlp download succeeded on retry video=%s attempt=%d/%d", video_ref, attempt, _DOWNLOAD_ATTEMPTS)
                return
            output = proc.stderr or proc.stdout or ""
            summary = ytdlp_error_summary(output)
            retry = attempt < _DOWNLOAD_ATTEMPTS and is_retryable_download_error(output)
            LOGGER.warning(
                "yt-dlp download failed video=%s attempt=%d/%d%s: %s",
                video_ref,
                attempt,
                _DOWNLOAD_ATTEMPTS,
                " (retrying)" if retry else "",
                summary,
            )
            if not retry:
                raise MediaError(summary)
            for partial in dl_dir.glob(partial_glob):
                if partial.is_file():
                    partial.unlink(missing_ok=True)

    def _run_json_cmd(self, cmd: list[str], *, env: dict[str, str], timeout: float = 60.0) -> dict[str, Any]:
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "yt-dlp failed").strip()
            raise MediaError(err[:300])
        try:
            return json.loads(proc.stdout)
        except ValueError as exc:
            raise MediaError("yt-dlp returned malformed JSON output") from exc

    def search_tracks(self, query: str, *, limit: int = 5, topic_only: bool = False) -> list[Candidate]:
        """Search YouTube tracks via ytsearch."""
        effective = query.strip()
        if topic_only and "topic" not in effective.lower():
            effective = f"{effective} Topic"
        with tempfile.TemporaryDirectory(dir=self._ensure_work_root()) as td:
            env = self._subproc_env(Path(td))
            cmd = [
                *self._ytdlp_base_args(),
                "--dump-single-json",
                "--flat-playlist",
                "--no-playlist",
                f"ytsearch{limit}:{effective}",
            ]
            payload = self._run_json_cmd(cmd, env=env, timeout=45.0)
        return parse_yt_search_payload(payload, kind="track")[:limit]

    def search_albums(self, query: str, *, limit: int = 5) -> list[Candidate]:
        """Search YouTube Music/YouTube playlists matching an album query."""
        encoded = quote_plus(query.strip())
        # sp=EgIQAw%3D%3D restricts YouTube results strictly to playlists.
        search_url = f"https://www.youtube.com/results?search_query={encoded}&sp=EgIQAw%3D%3D"
        with tempfile.TemporaryDirectory(dir=self._ensure_work_root()) as td:
            env = self._subproc_env(Path(td))
            cmd = [
                *self._ytdlp_base_args(),
                "--dump-single-json",
                "--flat-playlist",
                "--playlist-end",
                str(limit * 2),
                search_url,
            ]
            payload = self._run_json_cmd(cmd, env=env, timeout=45.0)
            albums = parse_yt_search_payload(payload, kind="album")[:limit]
            if albums:
                return albums
            fallback_cmd = [
                *self._ytdlp_base_args(),
                "--dump-single-json",
                "--flat-playlist",
                f"ytsearch{limit}:{query.strip()} full album",
            ]
            fb_payload = self._run_json_cmd(fallback_cmd, env=env, timeout=45.0)
            return parse_yt_search_payload(fb_payload, kind="track")[:limit]

    def inspect_playlist(self, url: str, *, max_tracks: int = 25) -> tuple[str, list[Candidate]]:
        """List playlist title and up to max_tracks entries."""
        with tempfile.TemporaryDirectory(dir=self._ensure_work_root()) as td:
            env = self._subproc_env(Path(td))
            cmd = [
                *self._ytdlp_base_args(),
                "--dump-single-json",
                "--flat-playlist",
                "--playlist-end",
                str(max_tracks),
                url,
            ]
            payload = self._run_json_cmd(cmd, env=env, timeout=60.0)
        playlist_title = str(payload.get("title") or "Album").strip()
        tracks = parse_yt_search_payload(payload, kind="track")
        return playlist_title, tracks[:max_tracks]

    def _ensure_work_root(self) -> Path:
        self.work_dir.mkdir(parents=True, exist_ok=True)
        return self.work_dir

    def verify_audio_file(self, path: Path) -> None:
        """Verify audio stream decodability via flac -t or ffmpeg decode pass."""
        if path.suffix.lower() == ".flac":
            proc = subprocess.run(
                ["flac", "-t", "--silent", str(path)],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            if proc.returncode != 0:
                raise MediaError(f"flac -t failed for {path.name}: {proc.stderr.strip()[:200]}")
            return

        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0 or proc.stderr.strip():
            raise MediaError(f"ffmpeg verify failed for {path.name}: {proc.stderr.strip()[:200]}")

    def _enrich_tags_from_info(
        self,
        audio_path: Path,
        info: dict[str, Any],
        *,
        album_override: str = "",
        track_index: int | None = None,
        total_tracks: int | None = None,
    ) -> tuple[str, str, str]:
        raw_title = str(info.get("track") or info.get("title") or audio_path.stem)
        raw_artist = str(info.get("artist") or info.get("creator") or "")
        raw_album = album_override or str(info.get("album") or "")
        uploader = str(info.get("uploader") or info.get("channel") or "")
        artist, title, album = clean_youtube_metadata(
            raw_title,
            uploader,
            artist_hint=raw_artist,
            album_hint=raw_album,
        )
        mf = MediaFile(str(audio_path))
        mf.title = mf.title or title
        mf.artist = mf.artist or artist
        mf.albumartist = mf.albumartist or artist
        mf.album = album_override or mf.album or album
        if track_index is not None and not mf.track:
            mf.track = track_index
        if total_tracks is not None and not mf.tracktotal:
            mf.tracktotal = total_tracks
        release_year = info.get("release_year")
        if isinstance(release_year, int) and not mf.year:
            mf.year = release_year
        elif not mf.year and isinstance(info.get("upload_date"), str) and len(info["upload_date"]) >= 4:
            try:
                mf.year = int(info["upload_date"][:4])
            except ValueError:
                pass
        mf.save()
        return str(mf.artist or artist), str(mf.album or album), str(mf.title or title)

    def _organize_with_beets(
        self,
        dl_dir: Path,
        staged_dir: Path,
        *,
        env: dict[str, str],
        singleton: bool,
    ) -> None:
        beets_dir = Path(env["BEETSDIR"])
        cfg = build_beets_config(beets_library=self.beets_library, staged_dir=staged_dir)
        cfg_path = beets_dir / "config.yaml"
        cfg_path.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")

        cmd = ["beet", "-c", str(cfg_path), "import", "-q"]
        if singleton:
            cmd.append("-s")
        cmd.append(str(dl_dir))

        proc = subprocess.run(
            cmd,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        if proc.returncode != 0:
            LOGGER.warning("beets exited %s, will salvage any leftover verified audio: %s", proc.returncode, proc.stderr[:200])

        # Fallback move for any verified files beets left untouched (e.g. odd tag edge case).
        for leftover in sorted(dl_dir.rglob("*")):
            if not leftover.is_file() or leftover.suffix.lower() not in _AUDIO_EXTS:
                continue
            mf = MediaFile(str(leftover))
            artist = sanitize_filename(str(mf.albumartist or mf.artist or "Unknown Artist"), "Unknown Artist")
            album = sanitize_filename(str(mf.album or "Singles"), "Singles")
            title = sanitize_filename(str(mf.title or leftover.stem), leftover.stem)
            prefix = f"{int(mf.track):02d} " if mf.track else ""
            fallback_rel = Path(artist) / album / f"{prefix}{title}{leftover.suffix.lower()}"
            dest = staged_dir / fallback_rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(leftover), str(dest))

    def download_track(self, url: str, *, video_id_hint: str = "", singleton: bool = True) -> ImportedTrack:
        """Download a single track as native M4A, verify, tag via beets, and atomic-copy to /music."""
        if video_id_hint:
            existing = self.index.find_existing(video_id_hint, self.music_dir)
            if existing:
                return ImportedTrack(
                    video_id=video_id_hint,
                    artist="",
                    album="",
                    title="",
                    rel_path=existing,
                    size_bytes=(self.music_dir / existing).stat().st_size,
                    skipped_existing=True,
                )

        with tempfile.TemporaryDirectory(dir=self._ensure_work_root()) as td:
            job_dir = Path(td)
            env = self._subproc_env(job_dir)
            dl_dir = job_dir / "dl"
            staged_dir = job_dir / "staged"
            dl_dir.mkdir(parents=True, exist_ok=True)
            staged_dir.mkdir(parents=True, exist_ok=True)

            cmd = [
                *self._ytdlp_base_args(),
                "--no-playlist",
                "-f",
                "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best",
                "--extract-audio",
                "--audio-format",
                "m4a",
                "--audio-quality",
                "0",
                "--add-metadata",
                "--embed-thumbnail",
                "--convert-thumbnails",
                "jpg",
                "--write-info-json",
                "--paths",
                str(dl_dir),
                "-o",
                "%(id)s.%(ext)s",
                url,
            ]
            # dl_dir is private to this job, so every file in it belongs to this track.
            self._run_download(cmd, env=env, dl_dir=dl_dir, partial_glob="*", video_ref=video_id_hint or "-")

            audio_files = [p for p in dl_dir.iterdir() if p.is_file() and p.suffix.lower() in _AUDIO_EXTS]
            if not audio_files:
                raise MediaError("yt-dlp produced no audio output file")
            audio_path = audio_files[0]

            info: dict[str, Any] = {}
            info_path = audio_path.with_suffix(".info.json")
            if info_path.is_file():
                info = json.loads(info_path.read_text(encoding="utf-8"))
                info_path.unlink(missing_ok=True)

            video_id = str(info.get("id") or video_id_hint or audio_path.stem)
            self.verify_audio_file(audio_path)
            artist, album, title = self._enrich_tags_from_info(audio_path, info)

            # Re-check index in case resolved video_id differs from initial hint.
            existing = self.index.find_existing(video_id, self.music_dir)
            if existing:
                return ImportedTrack(
                    video_id=video_id,
                    artist=artist,
                    album=album,
                    title=title,
                    rel_path=existing,
                    size_bytes=(self.music_dir / existing).stat().st_size,
                    skipped_existing=True,
                )

            self._organize_with_beets(dl_dir, staged_dir, env=env, singleton=singleton and not info.get("album"))
            staged_files = [p for p in staged_dir.rglob("*") if p.is_file() and p.suffix.lower() in _AUDIO_EXTS]
            if not staged_files:
                raise MediaError("beets organization produced no staged audio file")

            staged_file = staged_files[0]
            rel_path = staged_file.relative_to(staged_dir)
            dest = self.music_dir / rel_path
            copied = atomic_copy_to_library(staged_file, dest, overwrite=False)
            final_size = dest.stat().st_size
            result = ImportedTrack(
                video_id=video_id,
                artist=artist,
                album=album,
                title=title,
                rel_path=rel_path.as_posix(),
                size_bytes=final_size,
                skipped_existing=not copied,
            )
            self.index.record(result)
            return result

    def download_album(
        self,
        playlist_url: str,
        *,
        max_tracks: int = 25,
        album_title_hint: str = "",
    ) -> tuple[str, list[ImportedTrack]]:
        """Download up to max_tracks from a playlist/album as M4A, organize via beets, and copy atomically."""
        playlist_title, entries = self.inspect_playlist(playlist_url, max_tracks=max_tracks)
        if not entries:
            raise MediaError("歌单内未找到可下载的音轨")

        effective_album = album_title_hint.strip() or playlist_title
        imported: list[ImportedTrack] = []
        pending_entries: list[tuple[int, Candidate]] = []
        for idx, cand in enumerate(entries, start=1):
            existing = self.index.find_existing(cand.video_id, self.music_dir)
            if existing:
                imported.append(
                    ImportedTrack(
                        video_id=cand.video_id,
                        artist="",
                        album=effective_album,
                        title=cand.title,
                        rel_path=existing,
                        size_bytes=(self.music_dir / existing).stat().st_size,
                        skipped_existing=True,
                    )
                )
            else:
                pending_entries.append((idx, cand))

        if not pending_entries:
            return effective_album, imported

        total = len(entries)
        with tempfile.TemporaryDirectory(dir=self._ensure_work_root()) as td:
            job_dir = Path(td)
            env = self._subproc_env(job_dir)
            dl_dir = job_dir / "dl"
            staged_dir = job_dir / "staged"
            dl_dir.mkdir(parents=True, exist_ok=True)
            staged_dir.mkdir(parents=True, exist_ok=True)

            meta_by_stem: list[tuple[str, str, str, str]] = []
            for track_idx, cand in pending_entries:
                out_tpl = f"{track_idx:02d}_{cand.video_id}.%(ext)s"
                cmd = [
                    *self._ytdlp_base_args(),
                    "--no-playlist",
                    "-f",
                    "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio/best",
                    "--extract-audio",
                    "--audio-format",
                    "m4a",
                    "--audio-quality",
                    "0",
                    "--add-metadata",
                    "--embed-thumbnail",
                    "--convert-thumbnails",
                    "jpg",
                    "--write-info-json",
                    "--paths",
                    str(dl_dir),
                    "-o",
                    out_tpl,
                    cand.url,
                ]
                try:
                    self._run_download(
                        cmd,
                        env=env,
                        dl_dir=dl_dir,
                        partial_glob=f"{track_idx:02d}_{cand.video_id}.*",
                        video_ref=cand.video_id,
                    )
                except MediaError as exc:
                    LOGGER.warning("Track %s skipped during album download: %s", cand.video_id, exc)
                    continue
                audio_path = next((p for p in dl_dir.glob(f"{track_idx:02d}_{cand.video_id}.*") if p.suffix.lower() in _AUDIO_EXTS), None)
                if not audio_path:
                    continue
                info: dict[str, Any] = {}
                info_path = audio_path.with_suffix(".info.json")
                if info_path.is_file():
                    info = json.loads(info_path.read_text(encoding="utf-8"))
                    info_path.unlink(missing_ok=True)
                try:
                    self.verify_audio_file(audio_path)
                except MediaError as exc:
                    LOGGER.warning("Corrupt audio skipped %s: %s", cand.video_id, exc)
                    audio_path.unlink(missing_ok=True)
                    continue
                artist, album, title = self._enrich_tags_from_info(
                    audio_path,
                    info,
                    album_override=effective_album,
                    track_index=track_idx,
                    total_tracks=total,
                )
                meta_by_stem.append((cand.video_id, artist, album, title))

            if not meta_by_stem:
                if imported:
                    return effective_album, imported
                raise MediaError("专辑下载失败：没有音轨通过下载与完整性校验")

            self._organize_with_beets(dl_dir, staged_dir, env=env, singleton=False)
            staged_files = sorted(p for p in staged_dir.rglob("*") if p.is_file() and p.suffix.lower() in _AUDIO_EXTS)
            if not staged_files:
                raise MediaError("专辑整理未产出音频文件")

            meta_iter = list(meta_by_stem)
            for staged_file in staged_files:
                rel_path = staged_file.relative_to(staged_dir)
                dest = self.music_dir / rel_path
                copied = atomic_copy_to_library(staged_file, dest, overwrite=False)
                mf = MediaFile(str(staged_file))
                staged_title = str(mf.title or staged_file.stem)
                matched = _pop_matching_meta(meta_iter, staged_title)
                vid, artist, album, title = matched or ("", str(mf.artist or ""), str(mf.album or effective_album), staged_title)
                item = ImportedTrack(
                    video_id=vid,
                    artist=artist or str(mf.artist or ""),
                    album=album or str(mf.album or effective_album),
                    title=title,
                    rel_path=rel_path.as_posix(),
                    size_bytes=dest.stat().st_size,
                    skipped_existing=not copied,
                )
                self.index.record(item)
                imported.append(item)

        return effective_album, imported


def _pop_matching_meta(
    items: list[tuple[str, str, str, str]],
    staged_title: str,
) -> tuple[str, str, str, str] | None:
    needle = staged_title.lower().strip()
    for idx, entry in enumerate(items):
        if entry[3].lower().strip() == needle or needle in entry[3].lower():
            return items.pop(idx)
    if items:
        return items.pop(0)
    return None
