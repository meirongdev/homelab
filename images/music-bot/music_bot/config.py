"""Runtime configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def parse_allowed_user_ids(raw: str) -> frozenset[int]:
    """Parse comma/space-separated Telegram numeric user IDs fail-closed."""
    tokens = [tok.strip() for tok in raw.replace(";", ",").replace(" ", ",").split(",") if tok.strip()]
    if not tokens:
        return frozenset()
    ids: set[int] = set()
    for token in tokens:
        try:
            uid = int(token)
        except ValueError as exc:
            raise ValueError(f"Invalid Telegram user ID in allowlist: {token!r}") from exc
        if uid <= 0:
            raise ValueError(f"Telegram user ID must be positive: {uid}")
        ids.add(uid)
    return frozenset(ids)


@dataclass(frozen=True)
class Config:
    """Validated runtime settings for music-bot."""

    telegram_bot_token: str
    telegram_allowed_user_ids: frozenset[int]
    telegram_api_base: str
    navidrome_url: str
    navidrome_user: str
    navidrome_pass: str
    litellm_base_url: str
    litellm_api_key: str
    litellm_chat_model: str
    litellm_asr_model: str
    music_dir: Path
    data_dir: Path
    work_dir: Path
    health_port: int
    search_limit: int
    max_album_tracks: int
    search_workers: int
    youtube_cookies_file: Path | None
    poll_timeout_sec: int

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        """Build Config from process environment or an explicit mapping."""
        src = os.environ if env is None else env
        token = src.get("TELEGRAM_BOT_TOKEN", "").strip()
        if not token:
            raise ValueError("TELEGRAM_BOT_TOKEN must be set")

        allowed_ids = parse_allowed_user_ids(src.get("TELEGRAM_ALLOWED_USER_IDS", ""))
        cookies_raw = src.get("YOUTUBE_COOKIES_FILE", "").strip()

        return cls(
            telegram_bot_token=token,
            telegram_allowed_user_ids=allowed_ids,
            telegram_api_base=src.get("TELEGRAM_API_BASE", "https://api.telegram.org").rstrip("/"),
            navidrome_url=src.get("NAVIDROME_URL", "http://navidrome.media.svc.cluster.local:4533").rstrip("/"),
            navidrome_user=src.get("NAVIDROME_USER", "").strip(),
            navidrome_pass=src.get("NAVIDROME_PASS", "").strip(),
            litellm_base_url=src.get("LITELLM_BASE_URL", "http://litellm.litellm.svc.cluster.local:4000").rstrip("/"),
            litellm_api_key=src.get("LITELLM_API_KEY", "").strip(),
            litellm_chat_model=src.get("LITELLM_CHAT_MODEL", "homelab/studio-first").strip(),
            litellm_asr_model=src.get("LITELLM_ASR_MODEL", "mlx-community__Qwen3-ASR-1.7B-8bit").strip(),
            music_dir=Path(src.get("MUSIC_DIR", "/music")),
            data_dir=Path(src.get("DATA_DIR", "/data")),
            work_dir=Path(src.get("WORK_DIR", "/tmp/music-bot")),
            health_port=int(src.get("HEALTH_PORT", "8080")),
            search_limit=max(1, min(8, int(src.get("SEARCH_LIMIT", "5")))),
            max_album_tracks=max(1, min(50, int(src.get("MAX_ALBUM_TRACKS", "25")))),
            search_workers=max(1, min(8, int(src.get("SEARCH_WORKERS", "2")))),
            youtube_cookies_file=Path(cookies_raw) if cookies_raw else None,
            poll_timeout_sec=max(5, min(60, int(src.get("POLL_TIMEOUT_SEC", "25")))),
        )

    def is_user_allowed(self, user_id: int | None) -> bool:
        """Fail-closed allowlist check for Telegram sender user ID."""
        return user_id is not None and bool(self.telegram_allowed_user_ids) and user_id in self.telegram_allowed_user_ids
