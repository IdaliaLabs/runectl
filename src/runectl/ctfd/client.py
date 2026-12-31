"""The one HTTP client for a CTFd scoreboard. Everything it returns is untrusted."""

from __future__ import annotations

import ipaddress
import json
import urllib.error
import urllib.request
from http.client import HTTPException, HTTPMessage
from pathlib import Path
from typing import IO, Any
from urllib.parse import urljoin, urlsplit

from runectl.errors import RunectlError, UsageError

MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024
_MAX_JSON_BYTES = 10 * 1024 * 1024
_TIMEOUT_S = 30.0


class CtfdError(RunectlError):
    """The scoreboard could not be reached, refused the request, or answered nonsense."""

    exit_code = 5


def printable(text: object) -> str:
    """Scoreboard text made safe to show on a terminal."""
    return "".join(c for c in str(text or "") if c.isprintable()).strip()


def _origin(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname or "", parts.port or (443 if parts.scheme == "https" else 80)


def _is_private(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False


class Client:
    def __init__(
        self,
        url: str,
        token: str,
        *,
        insecure: bool = False,
        max_bytes: int = MAX_DOWNLOAD_BYTES,
        timeout_s: float = _TIMEOUT_S,
    ) -> None:
        self.url = url.strip().rstrip("/")
        parts = urlsplit(self.url)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.query:
            raise UsageError("the scoreboard URL must look like https://ctf.example.test")
        if parts.scheme == "http" and not insecure and not _is_private(parts.hostname):
            raise UsageError(
                "refusing to send the access token over plain http; use https, or --insecure to override"
            )
        self._token = token.strip()
        if not self._token or not self._token.isascii() or not self._token.isprintable():
            raise UsageError("the access token is empty or holds characters a header cannot carry")
        self._max_bytes = max_bytes
        self._timeout_s = timeout_s
        client = self

        class Redirects(urllib.request.HTTPRedirectHandler):
            def redirect_request(
                self, req: urllib.request.Request, fp: IO[bytes], code: int, msg: str,
                headers: HTTPMessage, newurl: str,
            ) -> urllib.request.Request | None:
                if urlsplit(newurl).scheme not in ("http", "https"):
                    raise CtfdError("the scoreboard redirected to something that is not http")
                new = super().redirect_request(req, fp, code, msg, headers, newurl)
                if new is not None:
                    client._authorize(new)
                return new

        self._opener = urllib.request.build_opener(Redirects)

    def _authorize(self, request: urllib.request.Request) -> None:
        # Unredirected, so urllib never copies the token to wherever a redirect points.
        if _origin(request.full_url) == _origin(self.url):
            request.add_unredirected_header("Authorization", f"Token {self._token}")
            request.add_unredirected_header("Content-type", "application/json")

    def scrub(self, text: object) -> str:
        return printable(text).replace(self._token, "***")[:300]

    def _call(self, path: str, body: dict[str, object] | None = None) -> tuple[int, dict[str, Any]]:
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data)
        self._authorize(request)
        try:
            try:
                with self._opener.open(request, timeout=self._timeout_s) as response:
                    status, raw = response.status, response.read(_MAX_JSON_BYTES)
            except urllib.error.HTTPError as exc:
                with exc:
                    status, raw = exc.code, exc.read(_MAX_JSON_BYTES)
        except (OSError, ValueError, HTTPException) as exc:
            raise CtfdError(f"cannot reach the scoreboard: {self.scrub(exc)}") from exc
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = None
        return status, payload if isinstance(payload, dict) else {}

    def _data(self, path: str) -> Any:
        status, payload = self._call(path)
        if status == 401:
            raise CtfdError("the scoreboard rejected the access token")
        if status != 200 or not payload.get("success"):
            said = self.scrub(payload.get("message"))
            raise CtfdError(f"GET {path} failed: HTTP {status} {said}".rstrip())
        return payload.get("data")

    def challenges(self) -> list[dict[str, Any]]:
        """Open challenges; locked ones are left out."""
        data = self._data("/api/v1/challenges")
        if not isinstance(data, list):
            raise CtfdError("the scoreboard sent no challenge list")
        return [
            c for c in data
            if isinstance(c, dict) and isinstance(c.get("id"), int) and c.get("type") != "hidden"
        ]

    def challenge(self, challenge_id: int) -> dict[str, Any]:
        data = self._data(f"/api/v1/challenges/{int(challenge_id)}")
        if not isinstance(data, dict):
            raise CtfdError(f"the scoreboard sent nothing for challenge {challenge_id}")
        return data

    def attempt(self, challenge_id: int, flag: str) -> tuple[str, str]:
        """Submit one flag. Returns CTFd's status word and message; "unknown" if there is none."""
        code, payload = self._call(
            "/api/v1/challenges/attempt", {"challenge_id": challenge_id, "submission": flag}
        )
        data = payload.get("data")
        data = data if isinstance(data, dict) else {}
        status = str(data.get("status") or ("ratelimited" if code == 429 else "unknown"))
        return status, self.scrub(data.get("message") or payload.get("message") or f"HTTP {code}")

    def download(self, url: str, dest: Path) -> None:
        """Save one challenge file. The token goes only to the scoreboard's own origin."""
        try:
            full = urljoin(self.url + "/", url)
            if urlsplit(full).scheme not in ("http", "https"):
                raise CtfdError(f"{dest.name}: not an http download")
            request = urllib.request.Request(full)
            self._authorize(request)
            with self._opener.open(request, timeout=self._timeout_s) as response, dest.open("xb") as out:
                size = 0
                while chunk := response.read(65536):
                    size += len(chunk)
                    if size > self._max_bytes:
                        raise CtfdError(f"{dest.name}: larger than {self._max_bytes >> 20} MB")
                    out.write(chunk)
        except (OSError, ValueError, HTTPException) as exc:
            # The URL carries a file token, so it stays out of the message.
            reason = f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__
            raise CtfdError(f"{dest.name}: download failed ({reason})") from exc
