"""Read-only GitHub Releases update checker for Wuwa Tappo Companion."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

_VERSION_PATTERN = re.compile(r"^[vV]?(\d+(?:\.\d+){1,3})$")
_REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MAX_RESPONSE_BYTES = 1024 * 1024


@dataclass(frozen=True)
class LatestRelease:
    """The small, validated subset of a GitHub Release used by the UI."""

    tag_name: str
    version: str
    name: str
    url: str


def parse_version(value: str) -> tuple[int, ...]:
    """Parse a simple numeric version such as 1.6.2 or v1.6.2."""
    match = _VERSION_PATTERN.fullmatch(str(value or "").strip())
    if not match:
        raise ValueError(f"Некорректный номер версии: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer_version(candidate: str, installed: str) -> bool:
    """Return True only when candidate is numerically newer than installed."""
    latest_parts = parse_version(candidate)
    installed_parts = parse_version(installed)
    width = max(len(latest_parts), len(installed_parts))
    latest_parts += (0,) * (width - len(latest_parts))
    installed_parts += (0,) * (width - len(installed_parts))
    return latest_parts > installed_parts


def _release_url(repository: str, tag_name: str) -> str:
    safe_tag = quote(tag_name, safe="vV.-")
    return f"https://github.com/{repository}/releases/tag/{safe_tag}"


def fetch_latest_release(
    repository: str,
    *,
    timeout: float = 4.0,
    opener: Optional[Callable] = None,
) -> LatestRelease:
    """Fetch GitHub's latest published (non-draft, non-prerelease) release.

    This is a read-only request to GitHub's public Releases API. No token,
    account data, local settings, or Tappo files are sent.
    """
    repository = str(repository or "").strip()
    if not _REPOSITORY_PATTERN.fullmatch(repository):
        raise ValueError("Некорректное имя GitHub-репозитория")

    api_url = f"https://api.github.com/repos/{repository}/releases/latest"
    request = Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "WuwaTappoCompanion-UpdateChecker",
            "X-GitHub-Api-Version": "2026-03-10",
        },
        method="GET",
    )
    open_request = opener or urlopen
    try:
        with open_request(request, timeout=timeout) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError(
                "GitHub не нашёл опубликованный стабильный релиз. "
                "В Mirage0125/WuwaTappoCompanion пока нет Release с тегом vX.Y.Z."
            ) from exc
        if exc.code == 403:
            raise RuntimeError(
                "GitHub временно ограничил запросы к API. Повтори проверку позже."
            ) from exc
        raise RuntimeError(f"GitHub вернул HTTP {exc.code}: {exc.reason}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Не удалось подключиться к GitHub: {exc}") from exc

    if len(raw) > _MAX_RESPONSE_BYTES:
        raise RuntimeError("Ответ GitHub превышает допустимый размер")

    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("GitHub вернул некорректные данные о релизе") from exc

    if not isinstance(payload, dict):
        raise RuntimeError("GitHub вернул неожиданный формат релиза")
    if payload.get("draft") or payload.get("prerelease"):
        raise RuntimeError("GitHub вернул не опубликованный стабильный релиз")

    tag_name = str(payload.get("tag_name") or "").strip()
    version = tag_name[1:] if tag_name[:1].lower() == "v" else tag_name
    parse_version(version)  # Reject tags that cannot be compared safely.

    title = str(payload.get("name") or tag_name).strip() or tag_name
    return LatestRelease(
        tag_name=tag_name,
        version=version,
        name=title,
        # Do not trust an arbitrary URL from the API response. Construct the
        # release page from the repository and validated tag instead.
        url=_release_url(repository, tag_name),
    )


def check_for_update(
    installed_version: str,
    repository: str,
    *,
    timeout: float = 4.0,
    opener: Optional[Callable] = None,
) -> Optional[LatestRelease]:
    """Return the newer release, or None when the app is already up to date."""
    latest = fetch_latest_release(repository, timeout=timeout, opener=opener)
    if is_newer_version(latest.version, installed_version):
        return latest
    return None
