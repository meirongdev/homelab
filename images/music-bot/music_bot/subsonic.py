"""Minimal Subsonic API client for Navidrome scan & library lookup."""

from __future__ import annotations

import hashlib
import secrets
import time
from typing import Any

import requests

USER_AGENT = "homelab-music-bot/1.0"


class SubsonicError(RuntimeError):
    """Raised when a Navidrome Subsonic API call fails."""


class SubsonicClient:
    """Thin wrapper over Navidrome's Subsonic REST API (token+salt auth)."""

    def __init__(
        self,
        base_url: str,
        user: str,
        password: str,
        *,
        client_name: str = "homelab-music-bot",
        timeout: float = 15.0,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user = user
        self.password = password
        self.client_name = client_name
        self.timeout = timeout
        self._session = session or requests.Session()

    @property
    def configured(self) -> bool:
        """Return True if Navidrome URL and credentials are present."""
        return bool(self.base_url and self.user and self.password)

    def build_auth_params(self, salt: str | None = None) -> dict[str, str]:
        """Construct Subsonic 1.16.1 salted-MD5 authentication query parameters."""
        actual_salt = salt or secrets.token_hex(6)
        token = hashlib.md5((self.password + actual_salt).encode("utf-8")).hexdigest()
        return {
            "u": self.user,
            "t": token,
            "s": actual_salt,
            "v": "1.16.1",
            "c": self.client_name,
            "f": "json",
        }

    def _request(self, endpoint: str, extra_params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.configured:
            raise SubsonicError("Navidrome credentials not configured")
        params = self.build_auth_params()
        if extra_params:
            params.update({k: str(v) for k, v in extra_params.items()})
        url = f"{self.base_url}/rest/{endpoint}.view"
        try:
            resp = self._session.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.RequestException as exc:
            raise SubsonicError(f"Navidrome {endpoint} request failed: {type(exc).__name__}") from exc
        except ValueError as exc:
            raise SubsonicError(f"Navidrome {endpoint} returned invalid JSON") from exc

        sub = payload.get("subsonic-response", {})
        if sub.get("status") != "ok":
            err = sub.get("error", {})
            raise SubsonicError(f"Navidrome {endpoint} error {err.get('code')}: {err.get('message')}")
        return sub

    def ping(self) -> bool:
        """Check connectivity and authentication against Navidrome."""
        self._request("ping")
        return True

    def start_scan(self) -> dict[str, Any]:
        """Trigger an incremental Navidrome media library scan."""
        sub = self._request("startScan")
        return sub.get("scanStatus", {})

    def get_scan_status(self) -> dict[str, Any]:
        """Fetch current Navidrome scanStatus object."""
        sub = self._request("getScanStatus")
        return sub.get("scanStatus", {})

    def scan_and_wait(self, *, timeout_sec: float = 20.0, poll_interval: float = 1.5) -> dict[str, Any]:
        """Trigger scan and wait briefly until scanning finishes or timeout expires."""
        status = self.start_scan()
        deadline = time.monotonic() + timeout_sec
        while status.get("scanning") and time.monotonic() < deadline:
            time.sleep(poll_interval)
            status = self.get_scan_status()
        return status

    def search3(
        self,
        query: str,
        *,
        song_count: int = 5,
        album_count: int = 5,
        artist_count: int = 3,
    ) -> dict[str, Any]:
        """Query Navidrome catalog via Subsonic search3."""
        sub = self._request(
            "search3",
            {
                "query": query,
                "songCount": song_count,
                "albumCount": album_count,
                "artistCount": artist_count,
            },
        )
        return sub.get("searchResult3", {})
