"""GitHub Releases checker and verified Update.zip downloader."""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

_VERSION_PATTERN = re.compile(r"^[vV]?(\d+(?:\.\d+){1,3})$")
_TEST_RELEASE_PATTERN = re.compile(r"^(?:test|тест|beta|preview)\b", re.IGNORECASE)
_REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_MAX_RESPONSE_BYTES = 1024 * 1024
_MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
_MAX_EXE_DOWNLOAD_BYTES = 128 * 1024 * 1024
_MAX_ARCHIVE_UNPACKED_BYTES = 100 * 1024 * 1024
_MAX_ARCHIVE_FILES = 500


@dataclass(frozen=True)
class LatestRelease:
    """Validated release metadata used by the UI and automatic updater."""

    tag_name: str
    version: str
    name: str
    url: str
    repository: str = ""
    update_asset_name: str = ""
    update_url: str = ""
    checksum_asset_name: str = ""
    checksum_url: str = ""
    exe_asset_name: str = ""
    exe_url: str = ""
    exe_checksum_asset_name: str = ""
    exe_checksum_url: str = ""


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


def _release_asset_url(repository: str, tag_name: str, filename: str) -> str:
    safe_tag = quote(tag_name, safe="vV.-")
    safe_name = quote(filename, safe="._-")
    return f"https://github.com/{repository}/releases/download/{safe_tag}/{safe_name}"


def fetch_latest_release(
    repository: str,
    *,
    timeout: float = 4.0,
    opener: Optional[Callable] = None,
) -> LatestRelease:
    """Fetch GitHub's latest published (non-draft, non-prerelease) release."""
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
    parse_version(version)
    title = str(payload.get("name") or tag_name).strip() or tag_name
    if _TEST_RELEASE_PATTERN.match(title):
        raise RuntimeError(
            f"Тестовый релиз «{title}» пропущен: он не должен устанавливаться автоматически."
        )

    update_name = f"WuwaTappo_Companion_v{version}_Update.zip"
    checksum_name = update_name + ".sha256"
    raw_assets = payload.get("assets", [])
    asset_map = {
        str(item.get("name")): item
        for item in raw_assets
        if isinstance(item, dict) and item.get("name")
    } if isinstance(raw_assets, list) else {}

    update_asset = asset_map.get(update_name)
    checksum_asset = asset_map.get(checksum_name)
    update_url = ""
    checksum_url = ""
    if update_asset:
        expected = _release_asset_url(repository, tag_name, update_name)
        actual = str(update_asset.get("browser_download_url") or "")
        if actual and actual != expected:
            raise RuntimeError("GitHub вернул неожиданный адрес архива обновления")
        update_url = expected if actual == expected else ""
    if checksum_asset:
        expected = _release_asset_url(repository, tag_name, checksum_name)
        actual = str(checksum_asset.get("browser_download_url") or "")
        if actual and actual != expected:
            raise RuntimeError("GitHub вернул неожиданный адрес контрольной суммы")
        checksum_url = expected if actual == expected else ""

    exe_name = f"WuwaTappo_Companion_v{version}_Windows_x64.exe"
    exe_checksum_name = exe_name + ".sha256"
    exe_asset = asset_map.get(exe_name)
    exe_checksum_asset = asset_map.get(exe_checksum_name)
    exe_url = ""
    exe_checksum_url = ""
    if exe_asset:
        expected = _release_asset_url(repository, tag_name, exe_name)
        actual = str(exe_asset.get("browser_download_url") or "")
        if actual and actual != expected:
            raise RuntimeError("GitHub вернул неожиданный адрес EXE-сборки")
        exe_url = expected if actual == expected else ""
    if exe_checksum_asset:
        expected = _release_asset_url(repository, tag_name, exe_checksum_name)
        actual = str(exe_checksum_asset.get("browser_download_url") or "")
        if actual and actual != expected:
            raise RuntimeError("GitHub вернул неожиданный адрес SHA-256 EXE-сборки")
        exe_checksum_url = expected if actual == expected else ""

    return LatestRelease(
        tag_name=tag_name,
        version=version,
        name=title,
        url=_release_url(repository, tag_name),
        repository=repository,
        update_asset_name=update_name,
        update_url=update_url,
        checksum_asset_name=checksum_name,
        checksum_url=checksum_url,
        exe_asset_name=exe_name if exe_url else "",
        exe_url=exe_url,
        exe_checksum_asset_name=exe_checksum_name if exe_checksum_url else "",
        exe_checksum_url=exe_checksum_url,
    )


def check_for_update(
    installed_version: str,
    repository: str,
    *,
    timeout: float = 4.0,
    opener: Optional[Callable] = None,
) -> Optional[LatestRelease]:
    """Return the newer stable release, or None when already up to date."""
    latest = fetch_latest_release(repository, timeout=timeout, opener=opener)
    if is_newer_version(latest.version, installed_version):
        return latest
    return None


def _download_bytes(
    url: str,
    *,
    limit: int,
    timeout: float,
    opener: Optional[Callable],
    description: str,
) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "github.com":
        raise RuntimeError(f"Недоверенный адрес загрузки: {description}")
    request = Request(
        url,
        headers={
            "Accept": "application/octet-stream",
            "User-Agent": "WuwaTappoCompanion-Updater",
        },
        method="GET",
    )
    open_request = opener or urlopen
    try:
        with open_request(request, timeout=timeout) as response:
            data = response.read(limit + 1)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Не удалось скачать {description}: {exc}") from exc
    if len(data) > limit:
        raise RuntimeError(f"Файл {description} превышает допустимый размер")
    if not data:
        raise RuntimeError(f"GitHub вернул пустой файл: {description}")
    return data


def _validate_update_zip(data: bytes, expected_version: str) -> None:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (OSError, zipfile.BadZipFile) as exc:
        raise RuntimeError("GitHub вернул повреждённый ZIP-архив обновления") from exc

    with archive:
        files = []
        total_unpacked = 0
        names = set()
        for info in archive.infolist():
            name = info.filename
            if not name or "\\" in name or name.startswith("/"):
                raise RuntimeError("Архив содержит небезопасный путь")
            normalized = name[:-1] if name.endswith("/") else name
            path = PurePosixPath(normalized)
            if path.is_absolute() or not normalized or any(part in {"", ".", ".."} for part in normalized.split("/")):
                raise RuntimeError("Архив содержит небезопасный путь")
            if path.parts and ":" in path.parts[0]:
                raise RuntimeError("Архив содержит небезопасный путь")
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise RuntimeError("Архив содержит символическую ссылку")
            if info.flag_bits & 0x1:
                raise RuntimeError("Зашифрованные файлы в обновлении не поддерживаются")
            if info.is_dir():
                continue
            files.append(info)
            names.add(name)
            total_unpacked += info.file_size
            if len(files) > _MAX_ARCHIVE_FILES or total_unpacked > _MAX_ARCHIVE_UNPACKED_BYTES:
                raise RuntimeError("Архив обновления превышает допустимый объём")
            if info.file_size > 32 * 1024 * 1024:
                raise RuntimeError("Один из файлов обновления слишком велик")

        required = {
            "VERSION.txt",
            "wuwa_tappo_companion.py",
            "tappo_cdp.py",
            "localization.py",
            "update_checker.py",
            "Launch_Tappo_Elevated.ps1",
            "Cleanup_Legacy_CDP.ps1",
            "scripts/auto_update.ps1",
            "scripts/restart_companion.ps1",
            "assets/ui_bundle_parts/01.b64",
            "assets/ui_bundle_parts/02.b64",
            "assets/ui_bundle_parts/03.b64",
            "assets/ui_bundle_parts/04.b64",
            "assets/ui_bundle_parts/05.b64",
            "assets/ui_bundle_parts/06.b64",
            "assets/ui_bundle_parts/07.b64",
            "assets/ui_bundle_parts/08.b64",
            "assets/ui_bundle_parts/09.b64",
            "assets/ui_bundle_parts/10.b64",
        }
        missing = sorted(required - names)
        if missing:
            raise RuntimeError("В архиве отсутствуют обязательные файлы: " + ", ".join(missing))
        try:
            version_text = archive.read("VERSION.txt").decode("utf-8-sig").strip()
        except (KeyError, UnicodeDecodeError, RuntimeError) as exc:
            raise RuntimeError("Не удалось прочитать версию внутри архива") from exc
        if version_text != expected_version:
            raise RuntimeError(
                f"Версия архива ({version_text}) не совпадает с релизом ({expected_version})"
            )


def _write_download_atomically(target: Path, data: bytes) -> Path:
    """Replace a downloaded file atomically and remove partial temporary files on failure."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f"{target.name}.{uuid.uuid4().hex}.download")
    try:
        temporary.write_bytes(data)
        temporary.replace(target)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise
    return target


def download_update_archive_verified(
    release: LatestRelease,
    destination: str | Path,
    *,
    timeout: float = 60.0,
    opener: Optional[Callable] = None,
) -> tuple[Path, str]:
    """Download Update.zip, verify its published SHA-256 and return that digest."""
    expected_name = f"WuwaTappo_Companion_v{release.version}_Update.zip"
    expected_checksum = expected_name + ".sha256"
    if (
        release.update_asset_name != expected_name
        or release.checksum_asset_name != expected_checksum
        or not release.repository
    ):
        raise RuntimeError("У релиза нет полного комплекта файлов автоматического обновления")
    expected_update_url = _release_asset_url(release.repository, release.tag_name, expected_name)
    expected_checksum_url = _release_asset_url(release.repository, release.tag_name, expected_checksum)
    if release.update_url != expected_update_url or release.checksum_url != expected_checksum_url:
        raise RuntimeError("Адреса файлов обновления не совпадают с опубликованным релизом")

    archive_bytes = _download_bytes(
        release.update_url, limit=_MAX_DOWNLOAD_BYTES, timeout=timeout,
        opener=opener, description=expected_name,
    )
    checksum_bytes = _download_bytes(
        release.checksum_url, limit=4096, timeout=timeout,
        opener=opener, description=expected_checksum,
    )
    try:
        checksum_text = checksum_bytes.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise RuntimeError("Файл SHA-256 имеет неизвестную кодировку") from exc
    match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+)", checksum_text)
    actual_filename = ""
    if match:
        actual_filename = match.group(2).strip().replace("\\", "/").rsplit("/", 1)[-1]
    if not match or actual_filename != expected_name:
        raise RuntimeError("Файл SHA-256 имеет неверный формат или имя архива")
    actual_hash = hashlib.sha256(archive_bytes).hexdigest()
    if actual_hash.lower() != match.group(1).lower():
        raise RuntimeError("Контрольная сумма SHA-256 Update.zip не совпала; установка отменена")

    _validate_update_zip(archive_bytes, release.version)
    target = Path(destination).expanduser().resolve()
    downloaded_path = _write_download_atomically(target, archive_bytes)
    return downloaded_path, actual_hash.lower()


def download_update_archive(
    release: LatestRelease,
    destination: str | Path,
    *,
    timeout: float = 60.0,
    opener: Optional[Callable] = None,
) -> Path:
    """Compatibility wrapper returning only the downloaded archive path."""
    downloaded_path, _expected_sha256 = download_update_archive_verified(
        release, destination, timeout=timeout, opener=opener
    )
    return downloaded_path


def download_exe_update_verified(
    release: LatestRelease,
    destination: str | Path,
    *,
    timeout: float = 120.0,
    opener: Optional[Callable] = None,
) -> tuple[Path, str]:
    """Download a complete Windows EXE release and return its verified SHA-256."""
    expected_name = f"WuwaTappo_Companion_v{release.version}_Windows_x64.exe"
    expected_checksum = expected_name + ".sha256"
    if (
        release.exe_asset_name != expected_name
        or release.exe_checksum_asset_name != expected_checksum
        or not release.repository
    ):
        raise RuntimeError("У релиза нет полной Windows EXE-сборки с контрольной суммой")
    expected_exe_url = _release_asset_url(release.repository, release.tag_name, expected_name)
    expected_checksum_url = _release_asset_url(release.repository, release.tag_name, expected_checksum)
    if release.exe_url != expected_exe_url or release.exe_checksum_url != expected_checksum_url:
        raise RuntimeError("Адреса EXE-сборки не совпадают с опубликованным релизом")

    exe_bytes = _download_bytes(
        release.exe_url, limit=_MAX_EXE_DOWNLOAD_BYTES, timeout=timeout,
        opener=opener, description=expected_name,
    )
    checksum_bytes = _download_bytes(
        release.exe_checksum_url, limit=4096, timeout=timeout,
        opener=opener, description=expected_checksum,
    )
    try:
        checksum_text = checksum_bytes.decode("ascii").strip()
    except UnicodeDecodeError as exc:
        raise RuntimeError("Файл SHA-256 EXE имеет неизвестную кодировку") from exc
    match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(.+)", checksum_text)
    actual_filename = ""
    if match:
        actual_filename = match.group(2).strip().replace("\\", "/").rsplit("/", 1)[-1]
    if not match or actual_filename != expected_name:
        raise RuntimeError("Файл SHA-256 EXE имеет неверный формат или имя сборки")
    actual_hash = hashlib.sha256(exe_bytes).hexdigest()
    if actual_hash.lower() != match.group(1).lower():
        raise RuntimeError("Контрольная сумма EXE не совпала; установка отменена")
    if len(exe_bytes) < 1024 * 1024 or not exe_bytes.startswith(b"MZ"):
        raise RuntimeError("Загруженный файл не похож на корректную Windows EXE-сборку")

    target = Path(destination).expanduser().resolve()
    downloaded_path = _write_download_atomically(target, exe_bytes)
    return downloaded_path, actual_hash.lower()


def download_exe_update(
    release: LatestRelease,
    destination: str | Path,
    *,
    timeout: float = 120.0,
    opener: Optional[Callable] = None,
) -> Path:
    """Compatibility wrapper returning only the downloaded executable path."""
    downloaded_path, _expected_sha256 = download_exe_update_verified(
        release, destination, timeout=timeout, opener=opener
    )
    return downloaded_path
