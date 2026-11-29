# -*- coding: utf-8 -*-
"""Wuwa Tappo Companion — AFK click farming and native chest collection.

The monitor reads Tappo state through local WebView2/CDP. AFK mode can send
Chromium input directly to the pet's live DOM bounds or use an optional physical
screen-coordinate clicker. It also opens eligible native chest buttons. It never
calls game APIs or reads credentials.
"""
from __future__ import annotations

import base64
import hashlib
import io
import ctypes
import shutil
import json
import os
import re
import socket
import uuid
import subprocess
import sys
import tempfile
import zipfile
import webbrowser
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from tkinter import font as tkfont
from ctypes import wintypes
from typing import Iterable, Optional

import tappo_cdp
from localization import LocalizedStringVar, translate_text
from update_checker import (LatestRelease, check_for_update, download_update_archive_verified, download_exe_update_verified, fetch_latest_release, is_newer_version)

APP_NAME = "Wuwa Tappo Companion"
VERSION = "1.7.16"
GITHUB_REPOSITORY = "Mirage0125/WuwaTappoCompanion"
UPDATE_CHECK_TIMEOUT_SECONDS = 4.0
UPDATE_DOWNLOAD_TIMEOUT_SECONDS = 60.0

# Cumulative-click file format documented by LilaS-tw/wuwa-tappo-auto.
# This application independently implements a read-only reader for that format.
CLICK_XOR_KEY = b"kuro-mc-cumulative-click-v1"
CLICK_FILE_PATTERN = "cumulative_click_*.dat"
TAPPO_EXE_NAMES = {"wuwatappo.exe", "wuwa tappo.exe"}


def auto_install_updates_enabled_from_settings(data: dict) -> bool:
    """Require an explicit opt-in; migrate legacy preferences without inheriting v1.7.0 defaults."""
    if data.get("auto_install_updates_safe_default_migrated") is True:
        return data.get("auto_install_updates_opt_in") is True
    # v1.7.0/v1.7.1 wrote this new key even when it had become enabled by
    # default. Force one fresh opt-in instead of trusting that ambiguous value.
    if "auto_install_updates_opt_out" in data:
        return False
    # Preserve a deliberate opt-in from v1.6.9 and earlier settings formats.
    return data.get("auto_install_updates_opt_in", data.get("auto_install_updates", False)) is True

DEFAULT_INTERVAL_MS = 100
MIN_INTERVAL_MS = 20
MAX_INTERVAL_MS = 5000
POLL_MS = 1000
CDP_POLL_MS = 2000
AFK_POLL_SECONDS = 2.0
CHEST_READY_GRACE_SECONDS = 2.0
CHEST_CLICK_COST = 1000
CHEST_RETRY_SECONDS = 10.0
CHEST_CONFIRM_SECONDS = 10.0
CHEST_MAX_ATTEMPTS = 5
CHEST_DOM_SIDE = {"lower": "left", "upper": "right"}
PHYSICAL_CLICK_VERIFY_SECONDS = 4.0
PHYSICAL_CLICK_MIN_ATTEMPTS = 1

MODE_BOTH = "both"
MODE_FARM_ONLY = "farm_only"
MODE_CLICKER_ONLY = "clicker_only"
VALID_MODES = {MODE_BOTH, MODE_FARM_ONLY, MODE_CLICKER_ONLY}
MODE_LABELS = {
    MODE_BOTH: "Автофарм + автокликер",
    MODE_FARM_ONLY: "Только автофарм",
    MODE_CLICKER_ONLY: "Только автокликер",
}


# All custom rounded UI surfaces use the same visible contour thickness.
# 2.5 logical pixels gives a clear, stable border at the supported UI scales.
UI_OUTLINE_WIDTH = 2.5
UI_BASE_WIDTH = 996
UI_BASE_HEIGHT = 632
UI_SCALE_MIN = 0.85
UI_SCALE_MAX = 1.25


def calculate_auto_ui_scale(width: int, height: int) -> float:
    """Fit the UI to the available window size, clamped to 85–125%."""
    width_ratio = max(1, int(width)) / UI_BASE_WIDTH
    height_ratio = max(1, int(height)) / UI_BASE_HEIGHT
    fitted = min(width_ratio, height_ratio)
    return round(max(UI_SCALE_MIN, min(UI_SCALE_MAX, fitted)), 2)


def calculate_companion_dialog_geometry(
    owner_x: int,
    owner_y: int,
    owner_width: int,
    owner_height: int,
    screen_x: int,
    screen_y: int,
    screen_width: int,
    screen_height: int,
    requested_width: int,
    requested_height: int,
    margin: int = 24,
) -> tuple[int, int, int, int]:
    """Clamp a themed dialog to the virtual screen and center it on its owner."""
    screen_width = max(1, int(screen_width))
    screen_height = max(1, int(screen_height))
    screen_x = int(screen_x)
    screen_y = int(screen_y)
    margin = max(0, min(int(margin), screen_width // 4, screen_height // 4))

    width = min(max(1, int(requested_width)), max(1, screen_width - 2 * margin))
    height = min(max(1, int(requested_height)), max(1, screen_height - 2 * margin))

    if int(owner_width) > 1 and int(owner_height) > 1:
        center_x = int(owner_x) + int(owner_width) // 2
        center_y = int(owner_y) + int(owner_height) // 2
    else:
        center_x = screen_x + screen_width // 2
        center_y = screen_y + screen_height // 2

    min_x = screen_x + margin
    min_y = screen_y + margin
    max_x = screen_x + screen_width - margin - width
    max_y = screen_y + screen_height - margin - height
    x = min(max(min_x, center_x - width // 2), max_x)
    y = min(max(min_y, center_y - height // 2), max_y)
    return width, height, x, y


def rounded_frame_outline_bounds(
    canvas_width: float,
    canvas_height: float,
    padx: float,
    pady: float,
    border_width: float = UI_OUTLINE_WIDTH,
) -> tuple[float, float, float, float]:
    """Return contour bounds inside the padded Canvas, aligned to the Frame.

    Tk's default place bordermode clips a child Canvas to the Frame's interior
    area after padx/pady. RoundedFrame uses bordermode='outside' so the Canvas
    can overdraw those inner margins; the contour compensates for that offset.
    """
    stroke = max(0.5, float(border_width))
    gutter = stroke / 2.0 + 0.5  # Keep the whole antialiased stroke on-canvas.
    pad_x = max(0.0, float(padx))
    pad_y = max(0.0, float(pady))
    width = max(1.0, float(canvas_width))
    height = max(1.0, float(canvas_height))
    left = pad_x + gutter
    top = pad_y + gutter
    right = max(left + 1.0, width - pad_x - gutter)
    bottom = max(top + 1.0, height - pad_y - gutter)
    return left, top, right, bottom


def mode_features(mode: str) -> tuple[bool, bool]:
    """Return (clicker_enabled, chest_collector_enabled) for a user mode."""
    if mode not in VALID_MODES:
        raise ValueError(f"Неизвестный режим Companion: {mode}")
    return mode != MODE_FARM_ONLY, mode != MODE_CLICKER_ONLY


def mode_requires_cdp(mode: str) -> bool:
    """Only modes that collect chests require a live, logged-in CDP session."""
    _clicker_enabled, collector_enabled = mode_features(mode)
    return collector_enabled


def switch_state_label(enabled: bool) -> str:
    """Return a clear on/off label for native-drawn settings switches."""
    return "ВКЛ" if bool(enabled) else "ВЫКЛ"


def get_dynamic_loopback_port() -> int:
    """Ask Windows for an unused dynamic TCP port on the loopback interface."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


NAVIGATION_ICON_FILES = {
    "home": ("home.png", "homeA.png"),
    "auto": ("auto.png", "autoA.png"),
    "settings": ("set.png", "setA.png"),
    "logs": ("logs.png", "logsA.png"),
}


def navigation_icon_filename(page: str, active: bool) -> str:
    """Return the matching inactive or selected sidebar icon filename."""
    try:
        inactive_filename, active_filename = NAVIGATION_ICON_FILES[page]
    except KeyError as exc:
        raise ValueError(f"Неизвестная страница навигации: {page}") from exc
    return active_filename if active else inactive_filename


def app_resource_path(filename: str) -> Path:
    """Resolve a bundled resource both in source and PyInstaller builds."""
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return bundle_root / filename


def configure_app_window_icon(root: tk.Tk) -> bool:
    """Apply the bundled Wuwa Tappo artwork as the Windows window icon."""
    icon_path = app_resource_path("icon.ico")
    if not icon_path.is_file():
        return False
    try:
        # The default icon is inherited by the app's other Tk windows as well.
        root.iconbitmap(default=str(icon_path))
        return True
    except (tk.TclError, OSError):
        # Keep the application launchable if a platform cannot read ICO files.
        return False





_UI_ASSET_DATA_CACHE: dict[str, bytes] = {}
_UI_ASSET_ARCHIVE_CACHE: Optional[dict[str, bytes]] = None


def load_companion_photo(filename: str) -> tk.PhotoImage:
    """Load user-supplied Companion artwork, preferring the exact uploaded asset bundle."""
    global _UI_ASSET_ARCHIVE_CACHE
    if filename not in _UI_ASSET_DATA_CACHE:
        part_dir = app_resource_path("assets/ui_bundle_parts")
        parts = sorted(part_dir.glob("*.b64")) if part_dir.is_dir() else []
        if parts:
            try:
                encoded = "".join(path.read_text(encoding="ascii").strip() for path in parts)
                archive_bytes = base64.b64decode(encoded, validate=True)
                with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as archive:
                    names = set(archive.namelist())
                    required = {
                        "assets/WuwaTappoCompanionLogo.png",
                        "assets/home.png", "assets/homeA.png",
                        "assets/auto.png", "assets/autoA.png",
                        "assets/set.png", "assets/setA.png",
                        "assets/logs.png", "assets/logsA.png",
                        "assets/close.png", "assets/max.png", "assets/min.png",
                    }
                    missing = sorted(required - names)
                    if missing:
                        raise OSError("В комплекте графики Companion отсутствуют: " + ", ".join(missing))
                    _UI_ASSET_ARCHIVE_CACHE = {
                        name.removeprefix("assets/"): archive.read(name)
                        for name in sorted(required)
                    }
            except (OSError, ValueError, zipfile.BadZipFile, KeyError) as exc:
                write_launch_log(f"Не удалось прочитать комплект UI-ресурсов Companion: {exc}")
                _UI_ASSET_ARCHIVE_CACHE = {}
        else:
            _UI_ASSET_ARCHIVE_CACHE = {}
        _UI_ASSET_DATA_CACHE.update(_UI_ASSET_ARCHIVE_CACHE)
    data = _UI_ASSET_DATA_CACHE.get(filename)
    if data is not None:
        return tk.PhotoImage(data=base64.b64encode(data).decode("ascii"))
    fallback = app_resource_path(f"assets/{filename}")
    if not fallback.is_file():
        raise FileNotFoundError(f"Не найден графический ресурс Companion: {filename}")
    return tk.PhotoImage(file=str(fallback))


def discover_font_families(available: Iterable[str]) -> tuple[Optional[str], Optional[str]]:
    """Select the Cyrillic UI face and the Latin-only numeric face separately."""
    names = {str(name).casefold(): str(name) for name in available}
    ui = next((names[key.casefold()] for key in ("Faberge",) if key.casefold() in names), None)
    digits = next((names[key.casefold()] for key in ("Lagu Sans", "LaguSans-Regular", "LaguSans")
                   if key.casefold() in names), None)
    return ui, digits


def font_for_label_text(base_font, number_family: str, text: str):
    """Use a Latin numeric family for any label string containing digits."""
    if not any(character.isdigit() for character in str(text or "")):
        return base_font
    if isinstance(base_font, (tuple, list)) and len(base_font) >= 2:
        size = int(base_font[1])
        weight = str(base_font[2]) if len(base_font) >= 3 else "normal"
        return (number_family, size, weight)
    return base_font


def load_private_fonts(root: tk.Tk) -> tuple[list[Path], Optional[str], Optional[str]]:
    """Load bundled fonts privately and return UI/numeric families."""
    before: set[str] = set()
    try:
        before = set(tkfont.families(root))
    except tk.TclError:
        pass

    loaded: list[Path] = []
    fonts_dir = app_resource_path("fonts")
    if IS_WINDOWS and fonts_dir.is_dir():
        try:
            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            add_font = gdi32.AddFontResourceExW
            add_font.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
            add_font.restype = ctypes.c_int
            for path in sorted(fonts_dir.iterdir()):
                if path.suffix.lower() in {".ttf", ".otf", ".ttc"} and path.is_file():
                    if add_font(str(path), 0x10, None):  # FR_PRIVATE
                        loaded.append(path)
        except (AttributeError, OSError):
            loaded = []

    try:
        root.update_idletasks()
        available = set(tkfont.families(root))
    except tk.TclError:
        available = before
    ui_family, number_family = discover_font_families(available)
    return loaded, ui_family, number_family

def unload_private_fonts(paths: list[Path]) -> None:
    if not IS_WINDOWS or not paths:
        return
    try:
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        remove_font = gdi32.RemoveFontResourceExW
        remove_font.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        remove_font.restype = wintypes.BOOL
        for path in paths:
            remove_font(str(path), 0x10, None)  # FR_PRIVATE
    except (AttributeError, OSError):
        pass


def _powershell_single_quote(value: str | Path | int) -> str:
    """Return a PowerShell single-quoted string literal."""
    return "'" + str(value).replace("'", "''") + "'"



def build_powershell_encoded_arguments(
    script_path: Path,
    named_values: dict[str, str | int],
    fallback_trace_path: Path,
    diagnostic_path: Path,
    status_path: Path,
) -> str:
    """Build a robust encoded bootstrap command for Windows PowerShell.

    Using -EncodedCommand avoids the different quoting rules between the
    Windows C runtime and Windows PowerShell's command-line parser. The
    bootstrap writes a marker before invoking the actual helper and records
    parser/runtime failures that would otherwise leave no helper log.
    """
    if "ExecutablePath" not in named_values or "Port" not in named_values:
        raise ValueError("Для elevated helper нужны параметры ExecutablePath и Port")

    helper_literal = _powershell_single_quote(script_path)
    fallback_literal = _powershell_single_quote(fallback_trace_path)
    diagnostic_literal = _powershell_single_quote(diagnostic_path)
    status_literal = _powershell_single_quote(status_path)

    parameter_lines = ["$helperArguments = @{"]
    for name, value in named_values.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", name):
            raise ValueError(f"Недопустимое имя параметра PowerShell: {name}")
        rendered = str(int(value)) if isinstance(value, int) else _powershell_single_quote(value)
        parameter_lines.append(f"    {name} = {rendered}")
    parameter_lines.append("}")

    bootstrap = "\n".join([
        "$ErrorActionPreference = 'Stop'",
        f"$bootstrapTrace = {fallback_literal}",
        f"$diagnosticPath = {diagnostic_literal}",
        f"$statusPath = {status_literal}",
        f"$helperPath = {helper_literal}",
        "$bootstrapLine = '[{0}] POWERSHELL BOOTSTRAP STARTED' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff')",
        "foreach ($logPath in @($bootstrapTrace, $diagnosticPath)) {",
        "    try { [System.IO.File]::AppendAllText($logPath, $bootstrapLine + [Environment]::NewLine, [System.Text.Encoding]::UTF8) } catch { }",
        "}",
        *parameter_lines,
        "try {",
        "    & $helperPath @helperArguments",
        "}",
        "catch {",
        "    $errorText = $_.Exception.ToString()",
        "    $errorLine = '[{0}] BOOTSTRAP ERROR: {1}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff'), $errorText",
        "    foreach ($logPath in @($bootstrapTrace, $diagnosticPath)) {",
        "        try { [System.IO.File]::AppendAllText($logPath, $errorLine + [Environment]::NewLine, [System.Text.Encoding]::UTF8) } catch { }",
        "    }",
        "    try {",
        "        $parent = Split-Path -Parent $statusPath",
        "        if (-not (Test-Path -LiteralPath $parent)) { [System.IO.Directory]::CreateDirectory($parent) | Out-Null }",
        "        $payload = @{ status = 'error'; stage = 'powershell-bootstrap'; error = $errorText; time = (Get-Date).ToString('o') } | ConvertTo-Json -Compress",
        "        [System.IO.File]::WriteAllText($statusPath, $payload, [System.Text.UTF8Encoding]::new($false))",
        "    } catch {",
        "        $statusError = '[{0}] BOOTSTRAP STATUS WRITE FAILED: {1}' -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff'), $_.Exception.Message",
        "        try { [System.IO.File]::AppendAllText($bootstrapTrace, $statusError + [Environment]::NewLine, [System.Text.Encoding]::UTF8) } catch { }",
        "    }",
        "    exit 1",
        "}",
    ])
    encoded = base64.b64encode(bootstrap.encode("utf-16-le")).decode("ascii")
    return subprocess.list2cmdline([
        "-NoLogo", "-NoProfile", "-NonInteractive", "-STA",
        "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded,
    ])


def _elevated_helper_has_started(marker_paths: list[Path] | tuple[Path, ...]) -> bool:
    """Recognize a helper-owned marker, not Companion's pre-created fallback trace."""
    for marker in marker_paths:
        try:
            content = marker.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if "HELPER STARTED" in content or "POWERSHELL BOOTSTRAP STARTED" in content or "PID=" in content:
            return True
        try:
            payload = json.loads(content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict) and payload.get("status") in {
            "helper-started", "closing-existing", "preparing", "started", "ready", "unverified", "error", "close-failed", "exited"
        }:
            return True
    return False


def wait_for_elevated_helper_start(
    process_handle,
    marker_paths: list[Path] | tuple[Path, ...],
    timeout: float = 10.0,
) -> None:
    """Wait for the exact elevated PowerShell process to prove its script started."""
    kernel32_local = ctypes.WinDLL("kernel32", use_last_error=True)
    wait_for_single = kernel32_local.WaitForSingleObject
    wait_for_single.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait_for_single.restype = wintypes.DWORD
    get_exit_code = kernel32_local.GetExitCodeProcess
    get_exit_code.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    get_exit_code.restype = wintypes.BOOL
    terminate_process = kernel32_local.TerminateProcess
    terminate_process.argtypes = [wintypes.HANDLE, wintypes.UINT]
    terminate_process.restype = wintypes.BOOL

    wait_object_0 = 0x00000000
    wait_timeout = 0x00000102
    wait_failed = 0xFFFFFFFF
    deadline = time.monotonic() + max(0.1, timeout)
    while time.monotonic() < deadline:
        if _elevated_helper_has_started(marker_paths):
            return
        result = wait_for_single(process_handle, 100)
        if result == wait_object_0:
            exit_code = wintypes.DWORD()
            if not get_exit_code(process_handle, ctypes.byref(exit_code)):
                raise ctypes.WinError(ctypes.get_last_error())
            raise OSError(
                f"Повышенный PowerShell завершился до запуска helper (код {exit_code.value}). "
                "Проверь журнал запуска и путь к локальной папке Companion."
            )
        if result not in (wait_timeout, wait_object_0):
            if result == wait_failed:
                raise ctypes.WinError(ctypes.get_last_error())
            raise OSError(f"Неизвестный результат ожидания PowerShell: 0x{result:08X}")

    # The helper writes its first marker before touching the registry or starting
    # Tappo. If it has not done so, terminate only this exact orphaned PowerShell.
    if not terminate_process(process_handle, 0xE0000001):
        raise ctypes.WinError(ctypes.get_last_error())
    termination_wait = wait_for_single(process_handle, 1000)
    if termination_wait != wait_object_0:
        raise OSError("PowerShell-helper не подтвердил завершение после тайм-аута запуска.")
    raise TimeoutError(
        f"PowerShell был запущен с UAC, но helper не подтвердил старт за {timeout:.0f} секунд. "
        "Неизвестный процесс не продолжит работу; временные настройки Tappo не создавались. "
        "Подробности сохранены в резервном trace."
    )


def shell_execute_elevated(
    executable: str,
    parameters: str,
    working_directory: str = "",
    startup_markers: Optional[list[Path] | tuple[Path, ...]] = None,
    startup_timeout: float = 10.0,
) -> None:
    """Run a helper with UAC elevation; optionally verify its script starts."""
    if not IS_WINDOWS:
        raise OSError("Повышенный запуск доступен только в Windows.")

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", ctypes.c_ulong),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = "runas"
    info.lpFile = executable
    info.lpParameters = parameters
    info.lpDirectory = working_directory or None
    info.nShow = 0  # SW_HIDE; PowerShell helper reports errors with a message box.

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        if info.hProcess:
            kernel32.CloseHandle(info.hProcess)
        if error == 1223:
            raise PermissionError("Запрос UAC был отменён. Wuwa Tappo не запускался.")
        raise ctypes.WinError(error)

    if not info.hProcess:
        raise OSError("Windows запустила PowerShell, но не вернула дескриптор процесса для проверки helper.")
    try:
        if startup_markers:
            wait_for_elevated_helper_start(info.hProcess, startup_markers, startup_timeout)
    finally:
        kernel32.CloseHandle(info.hProcess)


def powershell_executable() -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return str(Path(root) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe")


def exe_update_failed_version_path() -> Path:
    """Return the AppData marker that prevents automatic retry loops after rollback."""
    return settings_path().parent / "updates" / "exe_update_failed_version.txt"


def read_exe_update_failed_version() -> str:
    """Read the version whose automatic installation most recently rolled back."""
    try:
        version = exe_update_failed_version_path().read_text(encoding="ascii").strip()
    except OSError:
        return ""
    return version if re.fullmatch(r"\d+(?:\.\d+){1,3}", version) else ""


def should_block_automatic_exe_update(version: str, force_manual: bool = False) -> bool:
    """Block only automatic retries of the exact version that previously rolled back."""
    return not force_manual and bool(version) and read_exe_update_failed_version() == version


def record_exe_update_failed_version(version: str) -> None:
    """Persist a failed version atomically so the old app does not retry it forever."""
    if not re.fullmatch(r"\d+(?:\.\d+){1,3}", str(version)):
        return
    path = exe_update_failed_version_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(str(version), encoding="ascii")
        temporary.replace(path)
    except Exception:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise


def clear_exe_update_failed_version() -> None:
    """Clear the rollback marker after a later update starts successfully."""
    for path in (exe_update_failed_version_path(), exe_update_failed_version_path().with_suffix(".tmp")):
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def write_exe_update_log(log_path: Path, message: str) -> None:
    """Append a plain UTF-8 update-helper message to the existing session log."""
    try:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        with path.open("a", encoding="utf-8", errors="replace") as stream:
            stream.write(f"[{timestamp}] {message}\n")
    except OSError:
        pass


def wait_for_windows_process_exit(
    process_id: int,
    timeout: float = 90.0,
    on_wait_started=None,
) -> None:
    """Wait for the exact Companion process and signal only after its handle is secured."""
    if not IS_WINDOWS:
        raise OSError("EXE replacement is supported only on Windows.")

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE
    wait_for_single = kernel32.WaitForSingleObject
    wait_for_single.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait_for_single.restype = wintypes.DWORD
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL

    handle = open_process(0x00100000, False, int(process_id))  # SYNCHRONIZE
    if not handle:
        error = ctypes.get_last_error()
        if error == 87:  # ERROR_INVALID_PARAMETER: the process has already exited.
            if on_wait_started is not None:
                on_wait_started()
            return
        raise ctypes.WinError(error)

    try:
        if on_wait_started is not None:
            on_wait_started()
        result = wait_for_single(handle, max(1, int(timeout * 1000)))
        if result == 0x00000000:  # WAIT_OBJECT_0
            return
        if result == 0x00000102:  # WAIT_TIMEOUT
            raise TimeoutError("Companion did not close before the update timeout.")
        raise ctypes.WinError(ctypes.get_last_error())
    finally:
        close_handle(handle)


def prepare_exe_update_helper_copy(
    helper_directory: Path,
    source_executable: Optional[Path] = None,
) -> Path:
    """Copy the running app to AppData so the copy can replace the installed EXE."""
    source = Path(source_executable or sys.executable)
    if not source.is_file():
        raise FileNotFoundError(f"Running Companion executable was not found: {source}")
    directory = Path(helper_directory)
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / (
        f"WuwaTappoCompanion_UpdateHelper_{os.getpid()}_{uuid.uuid4().hex}.exe"
    )
    try:
        # copyfile does not copy the source EXE's old timestamp. The helper is
        # immediately visible to other Companion instances, so it must look new.
        shutil.copyfile(source, destination)
        if not files_match_exactly(source, destination):
            raise OSError("Temporary Companion helper copy does not match the running executable.")
        os.utime(destination, None)
    except Exception:
        try:
            destination.unlink()
        except OSError:
            pass
        raise
    return destination

def files_match_exactly(first_path: Path, second_path: Path) -> bool:
    """Compare two files byte-for-byte without loading the complete files into memory."""
    first = Path(first_path)
    second = Path(second_path)
    try:
        if first.stat().st_size != second.stat().st_size:
            return False
        with first.open("rb") as first_stream, second.open("rb") as second_stream:
            while True:
                first_chunk = first_stream.read(1024 * 1024)
                second_chunk = second_stream.read(1024 * 1024)
                if first_chunk != second_chunk:
                    return False
                if not first_chunk:
                    return True
    except OSError:
        return False


def acquire_exe_update_lock(lock_path: Path):
    """Acquire the shared update lock; return None if another helper owns it."""
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = path.open("a+b")
    try:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return stream
    except OSError:
        stream.close()
        return None


def release_exe_update_lock(stream) -> None:
    """Release the update lock; the tiny lock file is deliberately left in place."""
    try:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        stream.close()


def cleanup_stale_source_update_bootstraps(
    *, max_age_seconds: float = 900.0, now: Optional[float] = None
) -> None:
    """Remove abandoned source-update bootstrap folders after their maximum wait window."""
    temporary_root = Path(tempfile.gettempdir())
    cutoff = (time.time() if now is None else float(now)) - max(60.0, float(max_age_seconds))
    try:
        candidates = tuple(temporary_root.glob("WuwaTappoCompanion_Updater_*"))
    except OSError:
        return
    for candidate in candidates:
        try:
            if candidate.is_dir() and candidate.stat().st_mtime < cutoff:
                shutil.rmtree(candidate)
        except OSError:
            pass


def read_verified_update_archive(path: Path, expected_sha256: str) -> bytes:
    """Read an Update.zip only when it still matches the digest verified at download."""
    expected = str(expected_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise RuntimeError("Published SHA-256 for Update.zip is missing or malformed.")
    archive_path = Path(path)
    max_archive_bytes = 64 * 1024 * 1024
    if archive_path.stat().st_size > max_archive_bytes:
        raise RuntimeError("Update.zip exceeds the maximum permitted size; installation cancelled.")
    data = archive_path.read_bytes()
    if len(data) > max_archive_bytes or hashlib.sha256(data).hexdigest() != expected:
        raise RuntimeError("Update.zip no longer matches its published SHA-256; installation cancelled.")
    return data


def file_matches_sha256(path: Path, expected_sha256: str) -> bool:
    """Verify a file against a published SHA-256 without loading it into memory."""
    expected = str(expected_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        return False
    digest = hashlib.sha256()
    try:
        with Path(path).open("rb") as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
    except OSError:
        return False
    return digest.hexdigest() == expected


def build_exe_update_helper_arguments(
    helper_path: Path,
    target_exe: Path,
    archive_path: Path,
    parent_process_id: int,
    expected_version: str,
    log_path: Path,
    ready_path: Path,
    expected_sha256: str,
) -> list[str]:
    """Build the command line for the temporary copy of Companion."""
    return [
        str(helper_path),
        "--apply-exe-update",
        str(target_exe),
        str(archive_path),
        str(int(parent_process_id)),
        str(expected_version),
        str(log_path),
        str(ready_path),
        str(expected_sha256),
    ]


def start_companion_executable(
    executable_path: Path,
    startup_marker_path: Optional[Path] = None,
) -> subprocess.Popen:
    """Start Companion and optionally ask it to signal completed GUI startup."""
    executable = Path(executable_path)
    arguments = [str(executable)]
    if startup_marker_path is not None:
        arguments.extend(["--exe-update-started", str(startup_marker_path)])
    return subprocess.Popen(
        arguments,
        cwd=str(executable.parent),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
    )


def wait_for_companion_startup(
    process: subprocess.Popen,
    marker_path: Path,
    timeout: float = 30.0,
    stability_period: float = 2.0,
) -> None:
    """Wait for GUI startup confirmation and a short period of process stability."""
    marker = Path(marker_path)
    deadline = time.monotonic() + max(1.0, float(timeout))
    while True:
        if marker.is_file():
            exit_code = process.poll()
            if exit_code is not None:
                try:
                    marker.unlink()
                except OSError:
                    pass
                raise RuntimeError(
                    f"Updated Companion exited immediately after its startup signal (exit code {exit_code})."
                )
            try:
                marker.unlink()
            except OSError:
                pass

            stable_until = time.monotonic() + max(0.0, float(stability_period))
            while time.monotonic() < stable_until:
                exit_code = process.poll()
                if exit_code is not None:
                    raise RuntimeError(
                        f"Updated Companion exited during startup verification (exit code {exit_code})."
                    )
                time.sleep(min(0.2, max(0.0, stable_until - time.monotonic())))
            return

        exit_code = process.poll()
        if exit_code is not None:
            raise RuntimeError(
                f"Updated Companion exited before startup was confirmed (exit code {exit_code})."
            )
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Updated Companion did not confirm startup within {max(1.0, float(timeout)):.0f} seconds."
            )
        time.sleep(0.2)


def write_exe_update_startup_marker(marker_path: Path) -> None:
    """Signal that the updated Companion has entered its Tk event loop."""
    marker = Path(marker_path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("started", encoding="ascii")


def remove_exe_update_helper_when_unlocked(
    helper_path: Path,
    attempts: int = 60,
    retry_interval: float = 0.5,
) -> None:
    """Retry deleting a running helper copy after Windows releases its executable lock."""
    helper = Path(helper_path)
    for attempt in range(max(1, int(attempts))):
        try:
            helper.unlink()
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt + 1 < attempts:
                time.sleep(max(0.0, float(retry_interval)))


def replace_executable_with_retry(
    staged_path: Path,
    target_path: Path,
    *,
    timeout: float = 20.0,
    retry_interval: float = 0.25,
) -> None:
    """Retry an atomic EXE replacement while the PyInstaller bootloader releases its file lock."""
    staged = Path(staged_path)
    target = Path(target_path)
    deadline = time.monotonic() + max(0.1, float(timeout))
    last_error = None

    while True:
        try:
            os.replace(staged, target)
            return
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            retryable = isinstance(exc, PermissionError) or winerror in {5, 32, 33}
            if not retryable:
                raise
            last_error = exc
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Could not replace {target}; Windows kept the executable locked for {timeout:.1f} seconds."
                ) from last_error
            time.sleep(max(0.01, float(retry_interval)))


def stop_companion_process_tree(
    process: subprocess.Popen,
    *,
    timeout: float = 10.0,
) -> bool:
    """Stop a PyInstaller one-file bootloader and its Python child before rollback."""
    if process.poll() is not None:
        return True

    if IS_WINDOWS and isinstance(process, subprocess.Popen):
        tree_stopped = False
        try:
            system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
            taskkill_executable = system_root / "System32" / "taskkill.exe"
            if not taskkill_executable.is_file():
                return False
            result = subprocess.run(
                [str(taskkill_executable), "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
                timeout=max(1.0, float(timeout)),
            )
            tree_stopped = result.returncode == 0
        except (OSError, subprocess.SubprocessError):
            tree_stopped = False

        try:
            process.wait(timeout=max(1.0, float(timeout)))
        except subprocess.TimeoutExpired:
            pass
        return tree_stopped and process.poll() is not None

    try:
        process.terminate()
        process.wait(timeout=max(1.0, float(timeout)))
    except subprocess.TimeoutExpired:
        pass
    except Exception:
        pass
    return process.poll() is not None


def run_exe_update_helper(
    target_exe: Path,
    archive_path: Path,
    parent_process_id: int,
    expected_version: str,
    log_path: Path,
    ready_path: Path,
    expected_sha256: str,
    *,
    wait_for_parent=None,
    process_starter=None,
    startup_timeout: float = 30.0,
) -> int:
    """Install a verified EXE and require a real startup signal before accepting it."""
    target = Path(target_exe)
    archive = Path(archive_path)
    log = Path(log_path)
    ready = Path(ready_path)
    startup_marker = ready.with_name(ready.name + ".started")
    token = uuid.uuid4().hex
    staged = target.with_name(f"{target.name}.update-{token}.tmp")
    backup = target.with_name(f"{target.name}.backup-{token}.bak")
    use_windows_process_wait = wait_for_parent is None
    wait_for_parent = wait_for_parent or wait_for_windows_process_exit
    process_starter = process_starter or start_companion_executable
    parent_exited = False
    replacement_started = False
    new_process = None
    update_lock_stream = None

    try:
        expected_hash = str(expected_sha256 or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise RuntimeError("Published SHA-256 for the update EXE is missing or malformed.")

        update_lock_stream = acquire_exe_update_lock(ready.parent / ".exe-update.lock")
        if update_lock_stream is None:
            raise RuntimeError("Another EXE update is already in progress; this attempt was cancelled.")
        if not target.is_file():
            raise FileNotFoundError(f"Installed Companion EXE was not found: {target}")
        if not archive.is_file():
            raise FileNotFoundError(f"Downloaded update EXE was not found: {archive}")

        shutil.copy2(archive, staged)
        if not files_match_exactly(archive, staged):
            raise RuntimeError("Staged update EXE does not match the verified download; installation cancelled.")
        if not file_matches_sha256(staged, expected_hash):
            raise RuntimeError("Staged update EXE does not match the published SHA-256; installation cancelled.")
        with staged.open("rb") as stream:
            if staged.stat().st_size < 1048576 or stream.read(2) != b"MZ":
                raise RuntimeError("Downloaded file is not a valid Windows EXE.")

        ready.parent.mkdir(parents=True, exist_ok=True)
        write_exe_update_log(log, f"EXE v{expected_version} is staged; securing process wait before Companion closes.")

        if use_windows_process_wait:
            wait_for_parent(
                int(parent_process_id),
                90.0,
                on_wait_started=lambda: ready.write_text("ready", encoding="ascii"),
            )
        else:
            # Injected wait functions are used by unit tests; preserve their simple contract.
            ready.write_text("ready", encoding="ascii")
            wait_for_parent(int(parent_process_id), 90.0)
        parent_exited = True

        # Recheck after the old Companion closes, immediately before replacement.
        if not file_matches_sha256(staged, expected_hash):
            raise RuntimeError("Staged update EXE no longer matches the published SHA-256; replacement cancelled.")

        # Keep a byte-for-byte backup, then replace the target in one filesystem operation.
        shutil.copy2(target, backup)
        if not files_match_exactly(target, backup):
            raise RuntimeError("Previous Companion backup does not match the installed EXE; replacement cancelled.")
        # In --onefile builds, the Python child exits before its bootloader parent
        # releases the EXE image lock. Retry the atomic rename until that happens.
        replace_executable_with_retry(staged, target, timeout=20.0)
        replacement_started = True
        write_exe_update_log(log, f"Installed EXE v{expected_version}; waiting for GUI startup confirmation.")

        new_process = process_starter(target, startup_marker)
        wait_for_companion_startup(new_process, startup_marker, timeout=startup_timeout)

        try:
            backup.unlink()
        except OSError:
            pass
        try:
            archive.unlink()
        except OSError:
            pass
        clear_exe_update_failed_version()
        write_exe_update_log(
            log,
            f"Companion updated to v{expected_version}; GUI startup confirmed; PID={getattr(new_process, 'pid', 'unknown')}.",
        )
        return 0

    except Exception as exc:
        write_exe_update_log(log, f"EXE update failed: {exc}")

        new_process_stopped = new_process is None
        if new_process is not None:
            try:
                new_process_stopped = stop_companion_process_tree(
                    new_process, timeout=10.0
                )
                if not new_process_stopped:
                    write_exe_update_log(
                        log,
                        "Could not confirm termination of the updated Companion process tree.",
                    )
            except Exception as stop_error:
                new_process_stopped = new_process.poll() is not None
                if not new_process_stopped:
                    write_exe_update_log(
                        log,
                        f"Could not confirm updated process-tree termination: {stop_error}",
                    )

        restored = not replacement_started
        if replacement_started and backup.is_file():
            if not new_process_stopped:
                restored = False
                write_exe_update_log(
                    log,
                    f"Updated process is still running; previous EXE backup retained at {backup}.",
                )
            else:
                try:
                    replace_executable_with_retry(backup, target, timeout=20.0)
                    restored = True
                    write_exe_update_log(log, "Previous EXE restored from backup.")
                except OSError as restore_error:
                    restored = False
                    write_exe_update_log(log, f"Could not restore previous EXE; backup retained at {backup}: {restore_error}")

        if parent_exited and restored:
            try:
                record_exe_update_failed_version(expected_version)
                write_exe_update_log(
                    log,
                    f"Automatic retry of v{expected_version} is paused after rollback; use the manual restart action to retry.",
                )
            except Exception as marker_error:
                write_exe_update_log(log, f"Could not save failed update version marker: {marker_error}")
            try:
                process_starter(target)
                write_exe_update_log(log, "Previous Companion restarted after update failure.")
            except Exception as restart_error:
                write_exe_update_log(log, f"Could not restart previous Companion: {restart_error}")
        return 1

    finally:
        for temporary_path in (staged, ready, startup_marker):
            try:
                temporary_path.unlink()
            except OSError:
                pass
        if not replacement_started:
            try:
                backup.unlink()
            except OSError:
                pass
        if update_lock_stream is not None:
            release_exe_update_lock(update_lock_stream)


def cleanup_exe_update_helper_and_markers(helper_path: Path) -> None:
    """Remove a temporary helper and its handshake files after Windows releases its lock."""
    helper = Path(helper_path)
    remove_exe_update_helper_when_unlocked(helper)
    if helper.exists():
        return
    for marker in (
        Path(str(helper) + ".ready"),
        Path(str(helper) + ".ready.started"),
    ):
        try:
            marker.unlink()
        except OSError:
            pass


def schedule_exe_update_helper_cleanup(helper_path: Path) -> None:
    """Start bounded background cleanup for one temporary updater and its markers."""
    threading.Thread(
        target=cleanup_exe_update_helper_and_markers,
        args=(Path(helper_path),),
        name="CompanionUpdateHelperCleanup",
        daemon=True,
    ).start()


def cleanup_stale_exe_update_helpers(
    *, max_age_seconds: float = 900.0, now: Optional[float] = None
) -> None:
    """Clean only old updater copies; a second live Companion may just have created one."""
    helper_directory = settings_path().parent / "updates" / "helpers"
    if not helper_directory.is_dir():
        return
    cutoff = (time.time() if now is None else float(now)) - max(60.0, float(max_age_seconds))
    for helper_path in helper_directory.glob("WuwaTappoCompanion_UpdateHelper_*.exe"):
        try:
            if helper_path.is_file() and helper_path.stat().st_mtime < cutoff:
                schedule_exe_update_helper_cleanup(helper_path)
        except OSError:
            pass

    # A hard-killed helper can leave handshake markers behind. Never delete a marker
    # while its matching helper executable still exists or while the marker is recent:
    # another Companion instance may still be preparing that exact update.
    for marker in helper_directory.glob("WuwaTappoCompanion_UpdateHelper_*.exe.ready*"):
        helper_name = marker.name.split(".ready", 1)[0]
        if (helper_directory / helper_name).is_file():
            continue
        try:
            if marker.stat().st_mtime < cutoff:
                marker.unlink()
        except OSError:
            pass

HOTKEY_ID = 0xCA71
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
VK_END = 0x23
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
HOTKEY_VK_MAP = {
    "BackSpace":0x08,"Tab":0x09,"Return":0x0D,"Pause":0x13,"Escape":0x1B,
    "space":0x20,"Prior":0x21,"Page_Up":0x21,"Next":0x22,"Page_Down":0x22,
    "End":0x23,"Home":0x24,"Left":0x25,"Up":0x26,"Right":0x27,"Down":0x28,
    "Print":0x2C,"Insert":0x2D,"Delete":0x2E,"minus":0xBD,"equal":0xBB,
    "comma":0xBC,"period":0xBE,"slash":0xBF,"semicolon":0xBA,
    "apostrophe":0xDE,"quotedbl":0xDE,"bracketleft":0xDB,"braceleft":0xDB,
    "bracketright":0xDD,"braceright":0xDD,"backslash":0xDC,"bar":0xDC,
    "grave":0xC0,"asciitilde":0xC0,"plus":0xBB,"underscore":0xBD,
    "colon":0xBA,"less":0xBC,"greater":0xBE,"question":0xBF,
    "Caps_Lock":0x14,"Num_Lock":0x90,"Scroll_Lock":0x91,
    "Menu":0x5D,"KP_Enter":0x0D,"KP_Add":0x6B,"KP_Subtract":0x6D,
    "KP_Multiply":0x6A,"KP_Divide":0x6F,"KP_Decimal":0x6E,
}

def hotkey_keysym_to_vk(keysym: str) -> Optional[int]:
    """Map a Tk keysym to a Windows virtual-key code."""
    if not keysym:
        return None
    if len(keysym) == 1:
        char = keysym.upper()
        if "A" <= char <= "Z" or "0" <= char <= "9":
            return ord(char)
    if keysym in HOTKEY_VK_MAP:
        return HOTKEY_VK_MAP[keysym]
    match = re.fullmatch(r"F([1-9]|1[0-9]|2[0-4])", keysym, re.IGNORECASE)
    if match:
        return 0x70 + int(match.group(1)) - 1
    match = re.fullmatch(r"KP_([0-9])", keysym)
    if match:
        return 0x60 + int(match.group(1))
    return None

def tkinter_state_to_hotkey_modifiers(state: int, platform_name: Optional[str] = None) -> int:
    """Convert Tk's event.state bits to RegisterHotKey modifier flags.

    Tk uses different Alt state bits on Windows and X11-like systems. On
    Windows, 0x0008/0x0080 are not reliable Alt indicators for KeyPress events;
    the Alt key is reported as 0x20000. Treating those unrelated bits as Alt
    made ordinary keys appear as Alt+Key on some keyboard states.
    """
    try:
        state = int(state)
    except (TypeError, ValueError):
        return 0

    platform_name = platform_name or sys.platform
    modifiers = 0
    if state & 0x0004:  # Tk ControlMask
        modifiers |= MOD_CONTROL
    if state & 0x0001:  # Tk ShiftMask
        modifiers |= MOD_SHIFT

    if platform_name.startswith("win"):
        alt_mask = 0x20000  # Tk's Windows KeyPress Alt state
    else:
        alt_mask = 0x0008 | 0x0080  # Mod1 / right-hand Alt on X11-like systems
    if state & alt_mask:
        modifiers |= MOD_ALT
    return modifiers


def format_hotkey(key: str, modifiers: int) -> str:
    parts = []
    if modifiers & MOD_CONTROL: parts.append("Ctrl")
    if modifiers & MOD_ALT: parts.append("Alt")
    if modifiers & MOD_SHIFT: parts.append("Shift")
    parts.append(key)
    return "+".join(parts)


@dataclass(frozen=True)
class ClickSnapshot:
    count: int
    environment: str
    modified_ns: int
    path: Path


def decode_click_bytes(raw: bytes) -> dict:
    """Decode the Tappo local XOR-encoded JSON payload."""
    if not raw:
        raise ValueError("empty click file")
    decoded = bytes(byte ^ CLICK_XOR_KEY[index % len(CLICK_XOR_KEY)]
                    for index, byte in enumerate(raw))
    data = json.loads(decoded.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("click file payload is not an object")
    return data


def read_click_file(path: Path) -> Optional[ClickSnapshot]:
    """Read one click file. Never writes to or locks the source file."""
    try:
        stat = path.stat()
        raw = path.read_bytes()
        data = decode_click_bytes(raw)
        count = data.get("count")
        environment = data.get("environment")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            return None
        if not isinstance(environment, str) or not environment.strip():
            return None
        # The file name and payload should describe the same environment.
        expected = path.stem.removeprefix("cumulative_click_")
        if expected and environment != expected:
            return None
        return ClickSnapshot(count, environment, stat.st_mtime_ns, path)
    except (OSError, ValueError, UnicodeError, TypeError, json.JSONDecodeError):
        return None


def should_fallback_to_cdp(target_selected: bool, physical_attempts: int,
                           baseline_clicks: Optional[int], current_clicks: Optional[int],
                           elapsed_seconds: float) -> bool:
    """Choose the CDP backup only when physical clicks are not being counted."""
    if not target_selected or physical_attempts < PHYSICAL_CLICK_MIN_ATTEMPTS:
        return False
    if elapsed_seconds < PHYSICAL_CLICK_VERIFY_SECONDS:
        return False
    if not isinstance(current_clicks, int) or isinstance(current_clicks, bool):
        # Without a live counter there is no evidence that physical clicks failed.
        # Keep the physical clicker running; a CDP fallback can be evaluated once
        # the monitor has a comparable counter snapshot.
        return False
    if not isinstance(baseline_clicks, int) or isinstance(baseline_clicks, bool):
        return False
    return current_clicks <= baseline_clicks


def find_click_file(appdata: Optional[Path] = None) -> Optional[ClickSnapshot]:
    """Find the newest valid Wuwa Tappo click file across installed profiles."""
    root = appdata or Path(os.environ.get("APPDATA", ""))
    if not str(root) or not root.is_dir():
        return None

    candidates: list[ClickSnapshot] = []
    # Known Wuwa Tappo package folders. Only direct children are inspected.
    try:
        folders = list(root.glob("com.kuro.wuwatappo.*"))
    except OSError:
        return None
    for folder in folders:
        if not folder.is_dir():
            continue
        try:
            paths = list(folder.glob(CLICK_FILE_PATTERN))
        except OSError:
            continue
        for path in paths:
            snapshot = read_click_file(path)
            if snapshot is not None:
                candidates.append(snapshot)
    return max(candidates, key=lambda item: item.modified_ns) if candidates else None


def settings_path() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    folder = base / "WuwaTappoCompanion"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "settings.json"


# Each Companion process writes into its own session folder. Previous sessions
# are retained as complete archives, including both normal and helper logs.
_LOG_SESSION_ID = time.strftime("%Y%m%d-%H%M%S", time.localtime()) + "-" + uuid.uuid4().hex[:8]
MAX_ARCHIVED_LOG_SESSIONS = 10
_LOG_SESSION_LOCK_STREAM = None
_LOG_SESSION_LOCK_NAME = ".active.lock"
_LOG_SESSION_FOLDER_RE = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{8}$")


def log_root_path() -> Path:
    folder = settings_path().parent / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def log_session_path() -> Path:
    folder = log_root_path() / _LOG_SESSION_ID
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _lock_log_session(stream) -> None:
    """Lock one byte for this process so cleanup cannot remove a live session."""
    stream.seek(0, os.SEEK_END)
    if stream.tell() == 0:
        stream.write(b"\0")
        stream.flush()
    stream.seek(0)
    if os.name == "nt":
        import msvcrt
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_log_session(stream) -> None:
    try:
        stream.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def _try_lock_archived_session(folder: Path):
    """Return a lock stream for an inactive archive, or None if it is in use."""
    stream = None
    try:
        stream = (folder / _LOG_SESSION_LOCK_NAME).open("a+b")
        _lock_log_session(stream)
        return stream
    except OSError:
        if stream is not None:
            stream.close()
        # An inaccessible or locked folder is kept rather than risking deletion.
        return None


def prune_archived_log_sessions(
    current_session_id: Optional[str] = None,
    max_archived: int = MAX_ARCHIVED_LOG_SESSIONS,
    root: Optional[Path] = None,
) -> int:
    """Keep the newest archives and remove older inactive session folders.

    The current session is never considered for deletion. Folders with an active
    process lock are also protected. Only folders matching our generated session
    naming scheme are managed; unrelated files/folders are left untouched.
    """
    if max_archived < 0:
        raise ValueError("Лимит архивов не может быть отрицательным")
    archive_root = root or log_root_path()
    current_id = current_session_id or _LOG_SESSION_ID
    try:
        folders = [
            path for path in archive_root.iterdir()
            if path.is_dir() and not path.is_symlink()
            and path.name != current_id
            and _LOG_SESSION_FOLDER_RE.fullmatch(path.name)
        ]
    except OSError:
        return 0

    inactive = []
    for folder in folders:
        lock_stream = _try_lock_archived_session(folder)
        if lock_stream is not None:
            # Session IDs begin with a sortable local timestamp.
            inactive.append((folder.name, folder, lock_stream))

    inactive.sort(key=lambda item: item[0], reverse=True)
    removed = 0
    for _session_key, folder, lock_stream in inactive[max_archived:]:
        _unlock_log_session(lock_stream)
        lock_stream.close()
        try:
            shutil.rmtree(folder)
            removed += 1
        except OSError:
            # A locked/otherwise undeletable archive remains available for diagnosis.
            pass

    for _session_key, _folder, lock_stream in inactive[:max_archived]:
        _unlock_log_session(lock_stream)
        lock_stream.close()
    return removed


def activate_log_session() -> None:
    """Protect this process' current log folder, then prune older archives."""
    global _LOG_SESSION_LOCK_STREAM
    if _LOG_SESSION_LOCK_STREAM is not None:
        return
    try:
        stream = (log_session_path() / _LOG_SESSION_LOCK_NAME).open("a+b")
        _lock_log_session(stream)
    except OSError:
        if "stream" in locals():
            stream.close()
        # Logging must continue even if the lock cannot be established.
        return
    _LOG_SESSION_LOCK_STREAM = stream
    prune_archived_log_sessions(current_session_id=_LOG_SESSION_ID)


def launch_log_path() -> Path:
    return log_session_path() / "companion.log"


def helper_log_path(port: int) -> Path:
    """Return the helper log path inside this process' isolated log session."""
    if not 1 <= int(port) <= 65535:
        raise ValueError("Недопустимый локальный порт helper")
    return log_session_path() / f"helper-{int(port)}.log"


def write_launch_log(message: str) -> None:
    """Append a timestamped event to this Companion process' private log session."""
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        with launch_log_path().open("a", encoding="utf-8") as stream:
            stream.write(f"[{stamp}] {message}\n")
    except Exception:
        # Diagnostics must never prevent startup or interrupt the main UI.
        pass


AUTOSTART_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "Wuwa Tappo Companion"
AUTOSTART_LAUNCHER_FILENAME = "autostart_launcher.vbs"
AUTOSTART_LOG_FILENAME = "autostart.log"


def autostart_launcher_path() -> Path:
    """Return the per-user launcher path, outside the replaceable install folder."""
    return settings_path().with_name(AUTOSTART_LAUNCHER_FILENAME)


def autostart_log_path() -> Path:
    """Return the persistent diagnostic log for Windows startup attempts."""
    return settings_path().with_name(AUTOSTART_LOG_FILENAME)


def _vbs_string_literal(value: str | Path) -> str:
    """Quote a value as a VBScript string literal."""
    return '"' + str(value).replace('"', '""') + '"'


def build_autostart_launcher_script() -> str:
    """Build a hidden launcher that sets the working folder and records each attempt."""
    if not IS_WINDOWS:
        raise OSError("Автозапуск Windows доступен только в Windows.")

    frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        app_path = Path(sys.executable).resolve()
        working_directory = app_path.parent
        if not app_path.is_file():
            raise FileNotFoundError(f"Не найден EXE Companion: {app_path}")
        launch_mode = "frozen"
        start_script = None
        wscript = None
    else:
        app_path = Path(__file__).resolve()
        working_directory = app_path.parent
        start_script = app_path.with_name("Start.vbs")
        system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        wscript = system_root / "System32" / "wscript.exe"
        if not app_path.is_file():
            raise FileNotFoundError(f"Не найден файл Companion: {app_path}")
        if not start_script.is_file():
            raise FileNotFoundError(f"Не найден Start.vbs рядом с приложением: {start_script}")
        launch_mode = "source"

    lines = [
        "Option Explicit",
        "Dim shell, fso, appPath, workingDirectory, logPath, command, result",
        "Set shell = CreateObject(\"WScript.Shell\")",
        "Set fso = CreateObject(\"Scripting.FileSystemObject\")",
        f"appPath = {_vbs_string_literal(app_path)}",
        f"workingDirectory = {_vbs_string_literal(working_directory)}",
        f"logPath = {_vbs_string_literal(autostart_log_path())}",
        "",
        "Sub WriteLog(message)",
        "    On Error Resume Next",
        "    Dim stream",
        "    Set stream = fso.OpenTextFile(logPath, 8, True, -1)",
        "    stream.WriteLine Now & \" | \" & message",
        "    stream.Close",
        "    On Error GoTo 0",
        "End Sub",
        "",
        "If Not fso.FileExists(appPath) Then",
        "    WriteLog \"ERROR: application file is missing: \" & appPath",
        "    WScript.Quit 2",
        "End If",
        "",
        "On Error Resume Next",
        "shell.CurrentDirectory = workingDirectory",
        "If Err.Number <> 0 Then",
        "    WriteLog \"ERROR setting working directory: \" & Err.Description",
        "    Err.Clear",
        "End If",
        "On Error GoTo 0",
        "",
    ]
    if launch_mode == "frozen":
        lines.extend([
            'command = Chr(34) & appPath & Chr(34) & " --autostart-launch"',
        ])
    else:
        lines.extend([
            f"command = {_vbs_string_literal(wscript)} & \" //B //NoLogo \" & Chr(34) & {_vbs_string_literal(start_script)} & Chr(34) & \" --autostart-launch\"",
        ])
    lines.extend([
        "On Error Resume Next",
        "result = shell.Run(command, 0, False)",
        "If Err.Number <> 0 Then",
        "    WriteLog \"ERROR dispatching Companion: \" & Err.Description",
        "    Err.Clear",
        "    WScript.Quit 3",
        "End If",
        "On Error GoTo 0",
        f'WriteLog "LAUNCH DISPATCHED ({launch_mode}): " & appPath',
        "",
    ])
    return "\r\n".join(lines)


def write_autostart_launcher() -> Path:
    """Write and verify the hidden launcher in the user's LocalAppData folder."""
    path = autostart_launcher_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(build_autostart_launcher_script(), encoding="utf-16")
    temporary.replace(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise OSError("Не удалось создать сценарий автозапуска Companion.")
    return path


def write_autostart_log(message: str) -> None:
    """Append a best-effort UTF-16 diagnostic entry shared with the VBScript launcher."""
    try:
        path = autostart_log_path()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        line = f"[{stamp}] {message}\r\n"
        is_new = not path.exists() or path.stat().st_size == 0
        with path.open("ab") as stream:
            if is_new:
                stream.write(b"\xff\xfe")
            stream.write(line.encode("utf-16-le"))
    except OSError:
        pass


def build_autostart_command() -> str:
    """Build the per-user command that dispatches the persistent hidden launcher."""
    if not IS_WINDOWS:
        raise OSError("Автозапуск Windows доступен только в Windows.")
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    wscript = system_root / "System32" / "wscript.exe"
    launcher = autostart_launcher_path()
    return subprocess.list2cmdline([str(wscript), "//B", "//NoLogo", str(launcher)])


def read_autostart_command() -> Optional[str]:
    if not IS_WINDOWS:
        return None
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, AUTOSTART_RUN_KEY, 0,
            winreg.KEY_QUERY_VALUE | getattr(winreg, "KEY_WOW64_64KEY", 0),
        ) as key:
            value, _kind = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            return value if isinstance(value, str) else None
    except FileNotFoundError:
        return None


def set_autostart_enabled(enabled: bool, expected_command: Optional[str] = None) -> Optional[str]:
    """Enable/disable only this app's HKCU Run value; never overwrite foreign entries."""
    if not IS_WINDOWS:
        raise OSError("Автозапуск Windows доступен только в Windows.")
    import winreg
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE | getattr(winreg, "KEY_WOW64_64KEY", 0)
    if enabled:
        launcher = write_autostart_launcher()
        command = build_autostart_command()
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, AUTOSTART_RUN_KEY, 0, access) as key:
            try:
                current, _kind = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                current = None
            if current is not None and current not in {command, expected_command}:
                raise RuntimeError(
                    "В автозапуске уже есть другая запись WuwaTappoCompanion. "
                    "Она не изменена; проверь её в Диспетчере задач."
                )
            winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, command)
            verified, _kind = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            if verified != command:
                raise RuntimeError("Windows не подтвердила сохранение записи автозапуска.")
        return command

    expected = expected_command or build_autostart_command()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_RUN_KEY, 0, access) as key:
            try:
                current, _kind = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                return None
            if current != expected:
                raise RuntimeError(
                    "Запись автозапуска отличается от сохранённой Companion. "
                    "Она не удалена, чтобы не затронуть чужую настройку."
                )
            winreg.DeleteValue(key, AUTOSTART_VALUE_NAME)
            try:
                winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            except FileNotFoundError:
                try:
                    autostart_launcher_path().unlink(missing_ok=True)
                except OSError:
                    pass
                return None
            raise RuntimeError("Windows не подтвердила удаление записи автозапуска.")
    except FileNotFoundError:
        return None


# ---------------------------------------------------------------------------
# Windows process / mouse / hotkey support
# ---------------------------------------------------------------------------
IS_WINDOWS = os.name == "nt"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG), ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR),
        ]

    class INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", INPUTUNION)]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND), ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM), ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD), ("pt", POINT),
            ("lPrivate", wintypes.DWORD),
        ]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ULONG_PTR),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    kernel32.SetThreadExecutionState.restype = wintypes.DWORD
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.PeekMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    INPUT_MOUSE = 0
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ES_DISPLAY_REQUIRED = 0x00000002


def get_tappo_process_ids() -> list[int]:
    """Return PIDs for the original Tappo executable, without reading process memory."""
    if not IS_WINDOWS:
        return []
    handle = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if handle == INVALID_HANDLE_VALUE:
        return []
    process_ids: list[int] = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(handle, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.casefold() in TAPPO_EXE_NAMES and entry.th32ProcessID:
                process_ids.append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(handle, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(handle)
    return process_ids


def is_tappo_running() -> bool:
    """Check for the original app process without reading process memory."""
    return bool(get_tappo_process_ids())


def request_tappo_close(process_ids: list[int] | tuple[int, ...]) -> int:
    """Ask visible Tappo windows to close normally; never force-terminate the process."""
    if not IS_WINDOWS:
        return 0
    wanted = {int(pid) for pid in process_ids if int(pid) > 0}
    if not wanted:
        return 0

    requested: list[int] = []

    @WNDENUMPROC
    def enumerate_windows(hwnd, _lparam):
        process_id = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        pid = int(process_id.value)
        if pid in wanted and user32.IsWindowVisible(hwnd):
            if user32.PostMessageW(hwnd, 0x0010, 0, 0):  # WM_CLOSE
                requested.append(pid)
        return True

    user32.EnumWindows(enumerate_windows, 0)
    return len(requested)


def get_virtual_screen() -> tuple[int, int, int, int]:
    if not IS_WINDOWS:
        return 0, 0, 1280, 720
    x = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    y = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    width = user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
    height = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    if width <= 0 or height <= 0:
        x = y = 0
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)
    return x, y, width, height


def send_left_click() -> None:
    if not IS_WINDOWS:
        raise OSError("AFK-фарм доступен только в Windows 10/11.")
    events = (INPUT * 2)()
    events[0].type = INPUT_MOUSE
    events[0].mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, 0)
    events[1].type = INPUT_MOUSE
    events[1].mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)
    sent = user32.SendInput(2, events, ctypes.sizeof(INPUT))
    if sent != 2:
        error = ctypes.get_last_error()
        # Release explicitly if Windows only accepted the mouse-down event.
        release = (INPUT * 1)()
        release[0].type = INPUT_MOUSE
        release[0].mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, 0)
        user32.SendInput(1, release, ctypes.sizeof(INPUT))
        raise ctypes.WinError(error)


class RoundedFrame(tk.Frame):
    """Container with a rounded surface painted behind its child widgets."""
    def __init__(self, parent, *, fill: str, outside: str, outline: str,
                 radius: int = 16, padx: int = 12, pady: int = 9,
                 border_width: float = UI_OUTLINE_WIDTH, **kwargs):
        super().__init__(parent, bg=outside, bd=0, highlightthickness=0,
                         padx=padx, pady=pady, **kwargs)
        self._round_padx = int(padx)
        self._round_pady = int(pady)
        self._round_fill = fill
        self._round_outline = outline
        self._round_radius = radius
        self._round_border_width = max(0.5, float(border_width))
        self._round_canvas = tk.Canvas(self, bg=outside, bd=0,
                                       highlightthickness=0, takefocus=0)
        # Draw through the Frame's inner padding. The default "inside" mode
        # clips the Canvas at padx/pady, which hides its left and bottom outline.
        self._round_canvas.place(
            x=-self._round_padx, y=-self._round_pady,
            relwidth=1, relheight=1,
            width=2 * self._round_padx, height=2 * self._round_pady,
            bordermode="outside",
        )
        self._round_canvas.bind("<Configure>", self._redraw_round_surface, add="+")
        self.bind("<Configure>", lambda _event: self.after_idle(self._redraw_round_surface), add="+")

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        fill = kwargs.pop("fill", None)
        outline = kwargs.pop("outline", None)
        radius = kwargs.pop("radius", None)
        border_width = kwargs.pop("border_width", None)
        if "bg" in kwargs:
            self._round_fill = kwargs["bg"]
        if "background" in kwargs:
            self._round_fill = kwargs["background"]
        if fill is not None:
            self._round_fill = fill
        if outline is not None:
            self._round_outline = outline
        if radius is not None:
            self._round_radius = int(radius)
        if border_width is not None:
            self._round_border_width = max(0.5, float(border_width))
        result = super().configure(cnf, **kwargs)
        if hasattr(self, "_round_canvas"):
            self._redraw_round_surface()
        return result

    config = configure

    def _redraw_round_surface(self, event=None):
        canvas = self._round_canvas
        width = max(1, event.width if event is not None else canvas.winfo_width())
        height = max(1, event.height if event is not None else canvas.winfo_height())
        left, top, right, bottom = rounded_frame_outline_bounds(
            width, height, self._round_padx, self._round_pady,
            self._round_border_width,
        )
        radius = max(2.0, min(float(self._round_radius), (right-left)/2, (bottom-top)/2))
        points = [(left + radius, top), (right - radius, top)]
        corners = (
            (right-radius, top+radius, -90, 0),
            (right-radius, bottom-radius, 0, 90),
            (left+radius, bottom-radius, 90, 180),
            (left+radius, top+radius, 180, 270),
        )
        import math
        for cx, cy, start_deg, end_deg in corners:
            for step in range(1, 25):
                angle = math.radians(start_deg + (end_deg-start_deg)*step/24)
                points.append((cx + radius*math.cos(angle), cy + radius*math.sin(angle)))
            if end_deg == 0:
                points.append((right, bottom-radius))
            elif end_deg == 90:
                points.append((left+radius, bottom))
            elif end_deg == 180:
                points.append((left, top+radius))
        flat = [coordinate for point in points for coordinate in point]
        canvas.delete("round-surface")
        canvas.create_polygon(*flat, fill=self._round_fill, outline=self._round_outline,
                              width=self._round_border_width, smooth=False,
                              joinstyle="round", tags="round-surface")
        canvas.tk.call("lower", canvas._w)



class RoundedButton(tk.Canvas):
    """Canvas-backed button with rounded geometry and normal Tk command semantics."""
    OUTLINE_WIDTH = UI_OUTLINE_WIDTH
    def __init__(self, parent, *, text="", textvariable=None, command=None,
                 bg="#ffffff", fg="#222222", activebackground=None, activeforeground=None,
                 font=("Georgia", 10), number_font=None, padx=14, pady=8, radius=13, state="normal",
                 disabledforeground=None, disabledbackground=None, disabledoutline=None,
                 cursor="hand2", anchor="center", outline=None,
                 outside=None, image=None, compound="left", **kwargs):
        try:
            self._translator = getattr(parent.winfo_toplevel(), "_companion_translate", None)
        except (tk.TclError, AttributeError):
            self._translator = None
        if not callable(self._translator):
            self._translator = lambda value: str(value)
        self._text = self._translator(text)
        self._textvariable = textvariable
        self._command = command
        self._fill = bg
        self._outside = outside or bg
        self._fg = fg
        self._active_fill = activebackground or bg
        self._active_fg = activeforeground or fg
        self._font_spec = font
        self._number_font_spec = number_font
        self._font_obj = None
        self._padx = int(padx)
        self._pady = int(pady)
        self._radius = int(radius)
        self._state = state
        self._disabled_fg = disabledforeground or fg
        self._disabled_fill = disabledbackground or bg
        self._anchor = anchor
        self._outline = outline or bg
        self._disabled_outline = disabledoutline or self._outline
        self._image = image
        self._compound = compound
        self._image_gap = max(6, int(self._padx * 0.6))
        self._hovered = False
        super().__init__(parent, bg=self._outside, bd=0, highlightthickness=0,
                         cursor=cursor, takefocus=True, **kwargs)
        self._refresh_font()
        if self._textvariable is not None:
            self._text = str(self._textvariable.get())
            self._text_trace = self._textvariable.trace_add("write", self._refresh_text)
        self.bind("<Configure>", self._redraw, add="+")
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<Button-1>", self._invoke_event, add="+")
        self.bind("<Return>", self._invoke_event, add="+")
        self.bind("<space>", self._invoke_event, add="+")
        preferred_width, preferred_height = self._preferred_size()
        super().configure(width=preferred_width, height=preferred_height)
        self.after_idle(self._redraw)

    def _refresh_font(self):
        selected = self._font_spec
        if self._number_font_spec is not None and any(char.isdigit() for char in self._text):
            selected = self._number_font_spec
        self._font_obj = tkfont.Font(self, font=selected)

    def _preferred_size(self):
        if self._font_obj is None:
            self._refresh_font()
        content_width = self._font_obj.measure(self._text)
        content_height = self._font_obj.metrics("linespace")
        if self._image is not None and self._compound == "left":
            content_width += self._image.width() + self._image_gap
            content_height = max(content_height, self._image.height())
        return (max(28, content_width + self._padx * 2),
                max(28, content_height + self._pady * 2))

    def _refresh_text(self, *_):
        if self._textvariable is not None:
            self._text = str(self._textvariable.get())
            self._refresh_font()
            preferred_width, _ = self._preferred_size()
            super().configure(width=preferred_width)
            self._redraw()

    def _redraw(self, _event=None):
        if not self.winfo_exists():
            return
        width, height = max(1, self.winfo_width()), max(1, self.winfo_height())
        fill = self._disabled_fill if self._state == "disabled" else (
            self._active_fill if self._hovered else self._fill
        )
        fg = self._disabled_fg if self._state == "disabled" else (
            self._active_fg if self._hovered else self._fg
        )
        outline = self._disabled_outline if self._state == "disabled" else self._outline
        inset = self.OUTLINE_WIDTH / 2.0 + 0.5
        radius = min(float(self._radius), (height - 2*inset) / 2, (width - 2*inset) / 2)
        left, top, right, bottom = inset, inset, width-inset, height-inset
        import math
        points = []
        for cx, cy, start in ((left+radius, top+radius, 180),
                              (right-radius, top+radius, 270),
                              (right-radius, bottom-radius, 0),
                              (left+radius, bottom-radius, 90)):
            for step in range(25):
                angle = math.radians(start + step * 90 / 24)
                points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
        coords = [value for point in points for value in point]
        self.delete("all")
        self.create_polygon(*coords, fill=fill, outline=outline,
                             width=self.OUTLINE_WIDTH, smooth=False,
                             joinstyle="round", tags="rounded-button")
        if self._image is not None and self._compound == "left":
            image_width = self._image.width()
            text_width = self._font_obj.measure(self._text)
            content_width = image_width + self._image_gap + text_width
            if self._anchor == "w":
                content_left = self._padx
            elif self._anchor == "e":
                content_left = width - self._padx - content_width
            else:
                content_left = (width - content_width) / 2
            self.create_image(
                content_left + image_width / 2, height / 2,
                image=self._image, anchor="center", tags="rounded-button-icon",
            )
            self.create_text(
                content_left + image_width + self._image_gap, height / 2,
                text=self._text, fill=fg, font=self._font_obj,
                anchor="w", tags="rounded-button-text",
            )
        else:
            x = width / 2 if self._anchor == "center" else (
                self._padx if self._anchor == "w" else width-self._padx
            )
            self.create_text(x, height / 2, text=self._text, fill=fg, font=self._font_obj,
                             anchor=self._anchor, tags="rounded-button-text")

    def _on_enter(self, _event=None):
        self._hovered = True
        self._redraw()

    def _on_leave(self, _event=None):
        self._hovered = False
        self._redraw()

    def _invoke_event(self, _event=None):
        if self._state != "disabled" and callable(self._command):
            self._command()
        return "break"

    def invoke(self):
        if self._state != "disabled" and callable(self._command):
            return self._command()
        return None

    def configure(self, cnf=None, **kwargs):
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        canvas_options = {}
        custom = {"text", "textvariable", "command", "bg", "background", "fg", "foreground",
                  "activebackground", "activeforeground", "font", "number_font", "padx", "pady", "radius",
                  "state", "disabledforeground", "disabledbackground", "disabledoutline", "anchor",
                  "outline", "image", "compound", "cursor", "selectcolor", "outside"}
        for key, value in kwargs.items():
            if key not in custom:
                canvas_options[key] = value
            elif key == "text":
                self._text = self._translator(value)
            elif key == "textvariable":
                self._textvariable = value
                if value is not None:
                    self._text = str(value.get())
                    value.trace_add("write", self._refresh_text)
            elif key == "command":
                self._command = value
            elif key in {"bg", "background"}:
                self._fill = value
            elif key == "outside":
                self._outside = value
                canvas_options["bg"] = value
            elif key in {"fg", "foreground"}:
                self._fg = value
            elif key == "activebackground":
                self._active_fill = value
            elif key == "activeforeground":
                self._active_fg = value
            elif key == "font":
                self._font_spec = value
                self._refresh_font()
            elif key == "number_font":
                self._number_font_spec = value
                self._refresh_font()
            elif key == "padx":
                self._padx = int(value)
            elif key == "pady":
                self._pady = int(value)
            elif key == "radius":
                self._radius = int(value)
            elif key == "state":
                self._state = value
            elif key == "disabledforeground":
                self._disabled_fg = value
            elif key == "disabledbackground":
                self._disabled_fill = value
            elif key == "disabledoutline":
                self._disabled_outline = value
            elif key == "anchor":
                self._anchor = value
            elif key == "outline":
                self._outline = value
            elif key == "image":
                self._image = value
            elif key == "compound":
                self._compound = value
            elif key == "cursor":
                canvas_options["cursor"] = value
            elif key == "selectcolor":
                pass  # Backwards-compatible option from the former Radiobutton.
        if any(key in kwargs for key in {"font", "number_font", "image", "compound", "padx", "pady"}):
            preferred_width, preferred_height = self._preferred_size()
            canvas_options["width"] = preferred_width
            canvas_options["height"] = preferred_height
        result = super().configure(cnf, **canvas_options)
        if getattr(self, "_font_obj", None) is not None:
            self._redraw()
        return result

    config = configure

    def cget(self, key):
        custom_values = {"text": self._text, "bg": self._fill, "background": self._fill,
                         "fg": self._fg, "foreground": self._fg, "state": self._state,
                         "font": self._font_spec,
                         "disabledbackground": self._disabled_fill,
                         "disabledforeground": self._disabled_fg,
                         "disabledoutline": self._disabled_outline,
                         "image": self._image}
        return custom_values[key] if key in custom_values else super().cget(key)


class CompanionDialogs:
    """Drop-in messagebox-style API backed by Companion's themed modal."""

    def __init__(self, app):
        self.app = app

    def showerror(self, title, message, parent=None, **_kwargs):
        return self.app._show_companion_dialog("error", title, message, parent=parent)

    def showwarning(self, title, message, parent=None, **_kwargs):
        return self.app._show_companion_dialog("warning", title, message, parent=parent)

    def showinfo(self, title, message, parent=None, **_kwargs):
        return self.app._show_companion_dialog("info", title, message, parent=parent)

    def askyesno(self, title, message, parent=None, default=None, **_kwargs):
        return self.app._show_companion_dialog(
            "question", title, message, parent=parent, default=default
        )


class CompanionApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.locale = "ru"
        self._localized_vars: list[LocalizedStringVar] = []
        self.dialogs = CompanionDialogs(self)
        self.root._companion_translate = self._t
        self.session_helper_diagnostics: list[tuple[Path, Path]] = []
        self._log_refresh_after_id = None
        activate_log_session()
        write_launch_log("Сессия Companion начата")
        self.private_font_paths, private_family, number_family = load_private_fonts(root)
        self.ui_font_family = private_family or "Georgia"
        # Lagu Sans is Latin-only and is used only for numeric values. Its
        # bundled font files are loaded privately; Russian copy uses Faberge.
        self.number_font_family = number_family or "Segoe UI"
        self.root.title(f"{APP_NAME} v{VERSION}")
        self.root.geometry("996x632")
        self.root.minsize(820, 560)
        self.root.configure(bg="#f3f5f8")

        self.target: Optional[tuple[int, int]] = None
        self.running = False
        self.closing = False
        self.stop_event = threading.Event()
        self.click_count = 0

        self.snapshot: Optional[ClickSnapshot] = None
        self.last_monitor_check = 0.0
        self.tappo_running = False
        self.hotkey_thread: Optional[threading.Thread] = None
        self.hotkey_thread_id: Optional[int] = None
        self.hotkey_ready = threading.Event()
        self.hotkey_registered = False
        self.auto_chest_thread: Optional[threading.Thread] = None

        self.cdp_stop = threading.Event()
        self.cdp_thread: Optional[threading.Thread] = None
        self.cdp_state: Optional[dict] = None
        self.cdp_logged_in = False
        self.chest_timers = tappo_cdp.ChestTimerCache()
        self.cdp_status_var = self._localized_var("Запусти Wuwa Tappo кнопкой в Companion")
        self.balance_var = self._localized_var("—")
        self.live_clicks_var = tk.StringVar(value="—")
        self.synced_clicks_var = self._localized_var("Синхронизировано: — · Списано: —")
        self.lower_chest_var = self._localized_var("Нет данных")
        self.upper_chest_var = self._localized_var("Нет данных")
        self.cdp_updated_var = self._localized_var("Для баланса и таймеров запусти Tappo через Companion")
        self.launch_tappo_button = None
        self.select_tappo_button = None
        self.legacy_cleanup_button = None
        self.tappo_exe_path: Optional[str] = None
        self.tappo_process: Optional[subprocess.Popen] = None
        self.launch_status_path: Optional[Path] = None
        self.launch_cdp_port: Optional[int] = None
        self.launch_started_at: Optional[float] = None
        self.launch_pending = False
        self.launch_diagnostic_path: Optional[Path] = None
        self.launch_fallback_trace_path: Optional[Path] = None
        self.tappo_seen_running = False
        self.launch_feedback_active = False
        self.tappo_started_by_companion = False
        self.last_tappo_process_running = False
        self.external_tappo_prompted = False
        self.external_tappo_restart_pending = False
        self.external_tappo_restart_deadline = 0.0

        self.interval_var = tk.StringVar(value=str(DEFAULT_INTERVAL_MS))
        self.mode_var = tk.StringVar(value=MODE_BOTH)
        self.mode_hint_var = self._localized_var("Обе функции работают параллельно. Курсор занят автокликером.")
        self.active_mode = MODE_BOTH
        self.mode_buttons = []
        self.target_var = self._localized_var("Точка не выбрана")
        self.cdp_port: Optional[int] = None
        self.target_select_button = None
        self.target_clear_button = None
        self.tappo_state_var = self._localized_var("Проверяю Wuwa Tappo…")
        self.clicks_var = tk.StringVar(value="—")
        self.profile_var = self._localized_var("Войдите в WuwaTappo")
        self.updated_var = self._localized_var("Ожидание файла кликов")
        self.status_var = self._localized_var("AFK-фарм остановлен")
        self.session_count_var = self._localized_var("Отправлено Companion: 0")
        self.chest_auto_status_var = self._localized_var("Автосбор сундуков не запущен")
        self.hotkey_key = "End"
        self.hotkey_vk = VK_END
        self.hotkey_modifiers = 0
        self.hotkey_display_var = tk.StringVar(value="End")
        self.hotkey_summary_var = self._localized_var("Клавиша End")
        self.hotkey_var = self._localized_var("End — глобальная остановка AFK-фарма")
        self.nav_icon_cache: dict[tuple[str, str, str], tk.PhotoImage] = {}
        self.toolbar_icon_cache: dict[tuple[str, str], tk.PhotoImage] = {}
        self.require_tappo_var = tk.BooleanVar(value=True)
        self.autostart_var = tk.BooleanVar(value=False)
        self.auto_farm_on_start_var = tk.BooleanVar(value=False)
        self._restart_tappo_after_update_pending = False
        # Automatic installation must remain off until the user explicitly enables it.
        self.auto_install_updates_var = tk.BooleanVar(value=False)
        self.language_var = tk.StringVar(value="Русский")
        self.ui_scale = 1.0
        self._auto_scale_after_id = None
        self._auto_scale_rebuilding = False
        self.current_page = "home"
        self.palette: dict[str, str] = {}
        self.autostart_command: Optional[str] = None
        self.auto_farm_start_pending = False
        self.auto_farm_start_scheduled = False
        self.update_check_status_var = self._localized_var("Автопроверка при запуске")
        self._manual_update_check_busy = False
        self.manual_update_button = None
        self.restart_companion_button = None
        self.auto_install_updates_switch = None
        self._pending_update_release: Optional[LatestRelease] = None
        self._pending_update_archive: Optional[Path] = None
        self._pending_update_archive_sha256: Optional[str] = None
        self._pending_exe_update: Optional[Path] = None
        self._pending_exe_update_sha256: Optional[str] = None
        self._update_download_busy = False
        self._update_install_started = False
        self._update_installer_process: Optional[subprocess.Popen] = None
        self._update_installer_helper_path: Optional[Path] = None
        self._update_installer_ready_path: Optional[Path] = None
        self._update_installer_started_at: Optional[float] = None
        self._update_installer_ready_check_scheduled = False

        self._load_settings()
        self.hotkey_summary_var.set(f"Клавиша {self.hotkey_display_var.get()}")
        self._build_ui()
        self.root.bind_all("<Control-c>", self._copy_focused_text, add="+")
        self.root.bind_all("<Control-C>", self._copy_focused_text, add="+")
        self.root.bind("<Configure>", self._on_root_configure, add="+")
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self._monitor_tick)
        # Check GitHub in a background worker; a slow or unavailable network
        # must never delay opening the main Companion window.
        self._update_check_started = False
        self._update_check_thread: Optional[threading.Thread] = None
        self.root.after(1200, self._start_update_check)
        self.cdp_thread = threading.Thread(target=self._cdp_monitor_worker,
                                           name="TappoStateMonitor", daemon=True)
        self.cdp_thread.start()
        self._refresh_tappo_launch_controls()
        if self._restart_tappo_after_update_pending:
            self.root.after(1800, self._resume_tappo_after_update)
        elif self.auto_farm_on_start_var.get():
            self.root.after(1800, self._begin_auto_farm_on_start)

    # ------------------------------- UI ------------------------------------
    # ------------------------------- UI ------------------------------------
    THEMES = {
        "Основная белая тема": {
            "shell": "#8E5E43", "sidebar": "#8E5E43", "body": "#FEF1DC",
            "header": "#F6E4CC", "panel": "#FBEDD5", "panel_alt": "#FEF6DD",
            "text": "#8E5E43", "muted": "#8E7B6A", "accent": "#FED291",
            "accent_edge": "#EBCE9C", "button": "#8E5E43", "button_text": "#FEF1DC",
            "outline": "#EBCE9C", "selection_outline": "#8E5E43",
            "track": "#F6E4CC", "good": "#44CE7D",
            "warning": "#D6A36E", "error": "#DE586C", "info": "#0026FF",
            "entry": "#FEF1DC", "shadow": "#8E7B6A",
        },
    }

    def _ui_font(self, size: int, weight: str = "normal") -> tuple[str, int, str]:
        return (getattr(self, "ui_font_family", "Georgia"),
                max(7, int(size * getattr(self, "ui_scale", 1.0))), weight)

    def _number_font(self, size: int, weight: str = "normal") -> tuple[str, int, str]:
        """Use Lagu Sans for numeric values, with a safe system fallback."""
        return (getattr(self, "number_font_family", "Segoe UI"),
                max(7, int(size * getattr(self, "ui_scale", 1.0))), weight)

    def _smart_label(self, parent, cnf=None, **kwargs):
        """Create a label that switches digits to the dedicated Latin font.

        Tk/Windows font fallback handles Cyrillic glyphs when the numeric font
        is Latin-only, so mixed Russian text and numbers can stay in one label.
        """
        options = dict(cnf or {}) if isinstance(cnf, dict) else {}
        options.update(kwargs)
        use_numeric_font = bool(options.pop("numeric_font", True))
        base_font = options.get("font", self._ui_font(10))
        variable = options.get("textvariable")
        static_text = options.get("text", "")
        if isinstance(static_text, str):
            static_text = self._t(static_text)
            options["text"] = static_text

        def current_text() -> str:
            if variable is not None:
                try:
                    return str(variable.get())
                except (tk.TclError, AttributeError):
                    return ""
            return str(static_text or "")

        def selected_font():
            if not use_numeric_font:
                return base_font
            return font_for_label_text(
                base_font, getattr(self, "number_font_family", "Segoe UI"), current_text()
            )

        options["font"] = selected_font()
        label = tk.Label(parent, **options)
        label._companion_text_getter = lambda target=label, textvariable=variable: (
            str(textvariable.get()) if textvariable is not None else str(target.cget("text") or "")
        )
        label.configure(takefocus=False, cursor="xterm")
        label.bind("<Button-1>", lambda _event, target=label: target.focus_set(), add="+")
        label.bind("<Button-3>", lambda event, target=label: self._show_text_copy_menu(event, target), add="+")
        label.bind("<Control-c>", lambda _event, target=label: self._copy_label_widget(target), add="+")
        label.bind("<Control-C>", lambda _event, target=label: self._copy_label_widget(target), add="+")
        if variable is not None and hasattr(variable, "trace_add"):
            try:
                trace_id = variable.trace_add("write", lambda *_: label.configure(font=selected_font()))
                def remove_trace(event):
                    if event.widget is label:
                        try:
                            variable.trace_remove("write", trace_id)
                        except (tk.TclError, AttributeError):
                            pass
                label.bind("<Destroy>", remove_trace, add="+")
            except (tk.TclError, AttributeError):
                pass
        return label

    def _show_companion_dialog(
        self,
        kind: str,
        title: str,
        message: str,
        *,
        parent=None,
        default=None,
    ):
        """Show a themed, keyboard-accessible modal with reliable Windows focus."""
        fallback_value = False if kind == "question" else None
        result = {"value": fallback_value}
        finished = {"value": False}

        requested_owner = parent or self.root
        try:
            if not requested_owner.winfo_exists():
                requested_owner = self.root
            owner = requested_owner.winfo_toplevel()
            if not owner.winfo_exists():
                owner = self.root
        except (tk.TclError, AttributeError):
            owner = self.root

        try:
            previous_grab = owner.grab_current()
        except (tk.TclError, AttributeError):
            previous_grab = None
        try:
            previous_focus = owner.focus_get()
        except (tk.TclError, AttributeError):
            previous_focus = None

        try:
            scale = float(getattr(self, "ui_scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        scale = max(0.85, min(1.25, scale))

        def px(value: int) -> int:
            return max(1, int(round(value * scale)))

        p = self.palette or self._palette()
        try:
            owner.update_idletasks()
        except tk.TclError:
            pass

        dialog = tk.Toplevel(owner)
        dialog.withdraw()
        dialog.transient(owner)
        dialog.title(self._t(str(title)))
        dialog.configure(bg=p["shell"])
        dialog.resizable(False, False)
        dialog._companion_translate = self._t

        def finish(value):
            if finished["value"]:
                return
            finished["value"] = True
            result["value"] = value
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        close_value = False if kind == "question" else None
        dialog.protocol("WM_DELETE_WINDOW", lambda: finish(close_value))

        outer = tk.Frame(dialog, bg=p["shell"], padx=px(2), pady=px(2))
        outer.pack(fill="both", expand=True)
        card = RoundedFrame(
            outer, fill=p["panel"], outside=p["shell"], outline=p["outline"],
            radius=px(20), padx=0, pady=0, border_width=UI_OUTLINE_WIDTH,
        )
        card.pack(fill="both", expand=True)

        accent = (
            p["error"] if kind == "error"
            else p["warning"] if kind == "warning"
            else p["accent"]
        )
        symbol = "!" if kind in {"error", "warning"} else "?" if kind == "question" else "i"
        header = tk.Frame(card, bg=p["header"], padx=px(18), pady=px(12))
        header.pack(fill="x")
        tk.Label(
            header, text=symbol, bg=accent, fg=p["button"], width=2, height=1,
            font=self._ui_font(12, "bold"), relief="flat",
        ).pack(side="left", padx=(0, px(10)))
        self._smart_label(
            header, text=str(title), bg=p["header"], fg=p["text"],
            font=self._ui_font(13, "bold"), anchor="w", justify="left",
        ).pack(side="left", fill="x", expand=True)

        close_button = tk.Button(
            header, text="×", command=lambda: finish(close_value),
            bg=p["header"], fg=p["muted"], activebackground=p["accent"],
            activeforeground=p["button"], relief="flat", bd=0,
            highlightthickness=0, font=self._ui_font(16, "bold"),
            cursor="hand2", padx=px(5), takefocus=True,
        )
        close_button.pack(side="right")

        body = tk.Frame(card, bg=p["panel"], padx=px(22), pady=px(18))
        body.pack(fill="both", expand=True)
        clean_message = str(message or "")

        try:
            screen_x = int(owner.winfo_vrootx())
            screen_y = int(owner.winfo_vrooty())
            screen_width = int(owner.winfo_vrootwidth())
            screen_height = int(owner.winfo_vrootheight())
        except (tk.TclError, AttributeError, TypeError, ValueError):
            screen_x = screen_y = 0
            try:
                screen_width = int(owner.winfo_screenwidth())
                screen_height = int(owner.winfo_screenheight())
            except (tk.TclError, AttributeError, TypeError, ValueError):
                screen_width, screen_height = 1280, 800

        margin = px(24)
        available_width = max(1, screen_width - 2 * margin)
        width = min(px(480), available_width)
        wraplength = max(120, width - px(70))
        message_label = self._smart_label(
            body, text=clean_message, bg=p["panel"], fg=p["text"],
            font=self._ui_font(10), justify="left", anchor="w",
            wraplength=wraplength,
        )
        message_label.pack(fill="x", expand=True, anchor="w")

        buttons = tk.Frame(body, bg=p["panel"])
        buttons.pack(fill="x", pady=(px(17), 0))

        button_common = {
            "relief": "flat",
            "bd": 0,
            "highlightthickness": px(1),
            "highlightbackground": p["selection_outline"],
            "highlightcolor": p["selection_outline"],
            "font": self._ui_font(9, "bold"),
            "cursor": "hand2",
            "takefocus": True,
        }

        def make_button(text, command, *, background, foreground, active_background,
                        active_foreground, padx):
            return tk.Button(
                buttons,
                text=self._t(text),
                command=command,
                bg=background,
                fg=foreground,
                activebackground=active_background,
                activeforeground=active_foreground,
                padx=px(padx),
                pady=px(7),
                **button_common,
            )

        if kind == "question":
            affirmative = make_button(
                "Да", lambda: finish(True),
                background=p["accent"], foreground=p["button"],
                active_background=p["accent_edge"], active_foreground=p["button"],
                padx=20,
            )
            negative = make_button(
                "Нет", lambda: finish(False),
                background=p["panel_alt"], foreground=p["text"],
                active_background=p["accent"], active_foreground=p["button"],
                padx=20,
            )
            negative.pack(side="right", padx=(px(8), 0))
            affirmative.pack(side="right")
            default_is_no = str(default).casefold() in {"no", "cancel"}
            default_button = negative if default_is_no else affirmative
            default_button.configure(default="active")

            def activate_default(_event=None):
                finish(False if default_is_no else True)
                return "break"
        else:
            okay = make_button(
                "ОК", lambda: finish(None),
                background=p["accent"], foreground=p["button"],
                active_background=p["accent_edge"], active_foreground=p["button"],
                padx=24,
            )
            okay.pack(side="right")
            default_button = okay
            default_button.configure(default="active")

            def activate_default(_event=None):
                finish(None)
                return "break"

        dialog.bind("<Return>", activate_default)
        dialog.bind("<Escape>", lambda _event: (finish(close_value), "break")[1])

        # Set the width before measuring: the actual wrapped label height is
        # more reliable than estimating it from character counts.
        dialog.geometry(f"{width}x1")
        dialog.update_idletasks()
        requested_height = max(px(190), int(dialog.winfo_reqheight()) + px(6))
        try:
            owner_x = int(owner.winfo_rootx())
            owner_y = int(owner.winfo_rooty())
            owner_width = int(owner.winfo_width())
            owner_height = int(owner.winfo_height())
        except (tk.TclError, AttributeError, TypeError, ValueError):
            owner_x = owner_y = 0
            owner_width = owner_height = 0

        width, height, x, y = calculate_companion_dialog_geometry(
            owner_x, owner_y, owner_width, owner_height,
            screen_x, screen_y, screen_width, screen_height,
            width, requested_height, margin,
        )
        dialog.geometry(f"{width}x{height}+{x}+{y}")
        dialog.deiconify()
        try:
            dialog.lift(owner)
        except tk.TclError:
            try:
                dialog.lift()
            except tk.TclError:
                pass
        try:
            dialog.grab_set()
        except tk.TclError as exc:
            write_launch_log("Не удалось установить модальный захват окна Companion: " + str(exc))
        try:
            dialog.focus_force()
            default_button.focus_set()
        except tk.TclError:
            pass

        try:
            dialog.wait_window()
        finally:
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except tk.TclError:
                pass

            try:
                if previous_grab is not None and previous_grab.winfo_exists():
                    previous_grab.grab_set()
                elif previous_focus is not None and previous_focus.winfo_exists():
                    previous_focus.focus_set()
                elif owner.winfo_exists():
                    owner.focus_set()
            except (tk.TclError, AttributeError):
                pass

        return result["value"] if kind == "question" else None

    def _theme_asset_key(self) -> str:
        """The interface is fixed to the single supported light appearance."""
        return "white"

    def _nav_icon(self, page: str, active: bool) -> tk.PhotoImage:
        """Load the matching inactive or selected navigation glyph."""
        key = ("current", page, "active" if active else "inactive")
        if key not in self.nav_icon_cache:
            filename = navigation_icon_filename(page, active)
            self.nav_icon_cache[key] = load_companion_photo(filename)
        return self.nav_icon_cache[key]

    def _toolbar_icon(self, name: str) -> tk.PhotoImage:
        key = ("current", name)
        if key not in self.toolbar_icon_cache:
            filename = {"close": "close.png", "maximize": "max.png",
                        "minimize": "min.png"}.get(name)
            if filename is None:
                raise ValueError(f"Неизвестная кнопка заголовка: {name}")
            self.toolbar_icon_cache[key] = load_companion_photo(filename)
        return self.toolbar_icon_cache[key]

    def _t(self, value: object) -> str:
        return translate_text(value, self.locale)

    def _localized_var(self, value: str) -> LocalizedStringVar:
        variable = LocalizedStringVar(master=self.root, value=value, translator=self._t)
        self._localized_vars.append(variable)
        return variable

    def _restore_running_controls(self) -> None:
        if not self.running or not hasattr(self, "start_button"):
            return
        labels = {
            MODE_BOTH: "АВТОФАРМ + АВТОКЛИКЕР РАБОТАЮТ",
            MODE_FARM_ONLY: "АВТОФАРМ РАБОТАЕТ · КУРСОР СВОБОДЕН",
            MODE_CLICKER_ONLY: "АВТОКЛИКЕР РАБОТАЕТ",
        }
        self.start_button.configure(text=self._t(labels.get(self.active_mode, labels[MODE_BOTH])), state="disabled")
        self.stop_button.configure(state="normal")
        if getattr(self, "interval_entry", None) is not None:
            self.interval_entry.configure(state="disabled")
        for radio in getattr(self, "mode_buttons", []):
            radio.configure(state="disabled")
        self._update_target_controls()

    def _palette(self) -> dict[str, str]:
        return self.THEMES["Основная белая тема"]

    def _configure_ttk_styles(self) -> None:
        """Apply the fixed light palette to native ttk controls such as Combobox."""
        p = self.palette
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", fieldbackground=p["panel_alt"],
                        background=p["panel_alt"], foreground=p["text"],
                        selectbackground=p["accent"], selectforeground=p["button"],
                        arrowcolor=p["button"], bordercolor=p["panel_alt"],
                        lightcolor=p["panel_alt"], darkcolor=p["panel_alt"],
                        borderwidth=0, relief="flat", padding=(7, 5),
                        font=self._ui_font(10))
        style.map("TCombobox",
                  fieldbackground=[("readonly", p["panel_alt"]), ("disabled", p["panel"])],
                  foreground=[("readonly", p["text"]), ("disabled", p["muted"])],
                  selectbackground=[("readonly", p["panel_alt"])],
                  selectforeground=[("readonly", p["text"])])
        # Theme native popup lists as well as the visible field; otherwise
        # Tk's popdown Listbox falls back to the Windows #F0F0F0 system colour.
        self.root.option_add("*TCombobox*Listbox.background", p["panel_alt"])
        self.root.option_add("*TCombobox*Listbox.foreground", p["text"])
        self.root.option_add("*TCombobox*Listbox.selectBackground", p["accent"])
        self.root.option_add("*TCombobox*Listbox.selectForeground", p["button"])
        style.configure(
            "Companion.Vertical.TScrollbar",
            background=p["track"], troughcolor=p["body"], bordercolor=p["body"],
            arrowcolor=p["text"], lightcolor=p["track"], darkcolor=p["track"],
            relief="flat", borderwidth=0,
            width=max(9, int(10 * getattr(self, "ui_scale", 1.0))),
        )
        style.map(
            "Companion.Vertical.TScrollbar",
            background=[("pressed", p["accent_edge"]), ("active", p["accent"])],
            arrowcolor=[("disabled", p["muted"])],
        )
        style.configure(
            "Companion.TEntry",
            fieldbackground=p["entry"], background=p["entry"],
            foreground=p["text"], bordercolor=p["selection_outline"],
            lightcolor=p["entry"], darkcolor=p["entry"],
            borderwidth=0, relief="flat", padding=(7, 5),
            font=self._number_font(11),
        )
        style.map(
            "Companion.TEntry",
            fieldbackground=[("disabled", p["panel"]), ("focus", p["entry"])],
            foreground=[("disabled", p["muted"])],
        )

    def _style_combobox_popup(self, combo) -> None:
        """Remove the native grey popup list and apply the Companion palette."""
        p = self.palette
        try:
            popdown = str(self.root.tk.call("ttk::combobox::PopdownWindow", combo))
        except tk.TclError:
            return
        try:
            self.root.tk.call(
                f"{popdown}.f.l", "configure",
                "-background", p["panel_alt"], "-foreground", p["text"],
                "-selectbackground", p["accent"], "-selectforeground", p["button"],
                "-borderwidth", 0, "-highlightthickness", 0,
            )
        except tk.TclError:
            pass
        try:
            self.root.tk.call(
                f"{popdown}.f.sb", "configure",
                "-background", p["track"], "-troughcolor", p["body"],
                "-activebackground", p["accent_edge"],
                "-borderwidth", 0, "-highlightthickness", 0,
            )
        except tk.TclError:
            # Some Tk themes build the popdown scrollbar as a TTK element.
            pass

    def _build_ui(self) -> None:
        """Build the four connected pages using the supplied Wuwa Tappo design language."""
        self.palette = self._palette()
        p = self.palette
        self._configure_ttk_styles()
        scale = getattr(self, "ui_scale", 1.0)
        self.root.title(f"{APP_NAME} v{VERSION}")
        # Apply the requested initial size once only. Scale rebuilds must
        # preserve any size and position chosen by the user afterwards.
        if not getattr(self, "_initial_geometry_applied", False):
            # Match the compact Figma window frame (996×632 px). Long pages
            # remain scrollable; users can still resize the window manually.
            self.root.geometry("996x632")
            self.root.minsize(820, 560)
            self.root.resizable(True, True)
            self._initial_geometry_applied = True
        self.root.configure(bg=p["shell"])
        for child in self.root.winfo_children():
            child.destroy()

        # Thin dark rim and two-column shell follow the provided Figma frame.
        rim = tk.Frame(self.root, bg=p["shell"], bd=0)
        rim.pack(fill="both", expand=True, padx=2, pady=2)
        shell = tk.Frame(rim, bg=p["body"], bd=0)
        shell.pack(fill="both", expand=True, padx=2, pady=2)
        sidebar = tk.Frame(shell, bg=p["sidebar"], width=max(170, int(212 * scale)))
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        main = tk.Frame(shell, bg=p["body"], bd=0)
        main.pack(side="left", fill="both", expand=True)

        self._build_sidebar(sidebar)
        self._build_topbar(main)

        # Status variables remain attached for the monitor worker, while the
        # supplied mockup keeps the title bar free of an extra status strip.
        self.monitor_dot = self._smart_label(main, text="●", bg=p["header"], fg=p["warning"],
                                    font=("Segoe UI Symbol", max(9, int(11 * scale))))
        self.tappo_state_label = self._smart_label(main, textvariable=self.tappo_state_var,
                                          bg=p["header"], fg=p["text"], font=self._ui_font(9, "bold"))
        self.cdp_status_inline = self._smart_label(main, textvariable=self.cdp_status_var,
                                          bg=p["header"], fg=p["muted"], font=self._ui_font(8))

        # The rounded page card and its scrollbar are siblings. The rail sits
        # outside the card, matching the source SVG rather than consuming page width.
        content_area = tk.Frame(main, bg=p["body"], bd=0, highlightthickness=0)
        content_area.pack(fill="both", expand=True, padx=(int(24 * scale), int(9 * scale)),
                          pady=(int(24 * scale), int(15 * scale)))
        content_shell = RoundedFrame(
            content_area, fill=p["body"], outside=p["body"], outline=p["panel"],
            radius=int(38 * scale), padx=int(3 * scale), pady=int(3 * scale),
            border_width=UI_OUTLINE_WIDTH,
        )
        content_shell.pack(side="left", fill="both", expand=True)
        content_scrollbar = ttk.Scrollbar(
            content_area, orient="vertical",
            command=lambda *args: self.content_canvas.yview(*args),
            style="Companion.Vertical.TScrollbar",
        )
        content_scrollbar.pack(side="right", fill="y", padx=(int(8 * scale), 0))
        scroll_host = tk.Frame(content_shell, bg=p["body"])
        scroll_host.pack(fill="both", expand=True)
        self.content_canvas = tk.Canvas(scroll_host, bg=p["body"], highlightthickness=0, bd=0)
        self.content_canvas.configure(yscrollcommand=content_scrollbar.set)
        self.content_canvas.pack(fill="both", expand=True)
        self.page_stack = tk.Frame(self.content_canvas, bg=p["body"])
        self.content_window = self.content_canvas.create_window((0, 0), window=self.page_stack, anchor="nw")
        self.page_stack.bind("<Configure>", lambda _e: self.content_canvas.configure(
            scrollregion=self.content_canvas.bbox("all")))
        self.content_canvas.bind("<Configure>", lambda e: self.content_canvas.itemconfigure(
            self.content_window, width=e.width))
        self.root.unbind_all("<MouseWheel>")
        self.root.bind_all("<MouseWheel>", self._on_content_wheel)

        # Build each page once. Hidden pages retain live widget references for worker callbacks.
        self.pages: dict[str, tk.Frame] = {}
        for name, builder in (
            ("home", self._build_home_page),
            ("auto", self._build_auto_page),
            ("settings", self._build_settings_page),
            ("logs", self._build_logs_page),
        ):
            page = tk.Frame(self.page_stack, bg=p["body"], padx=0, pady=int(6 * scale))
            builder(page)
            self.pages[name] = page

        self._build_action_footer(main)
        self._show_page(getattr(self, "current_page", "home"))
        self._update_target_controls()
        self._on_mode_change()
        self._refresh_tappo_launch_controls()
        if self.running:
            self._restore_running_controls()

    def _panel(self, parent, *, bg: Optional[str] = None, padx: int = 15, pady: int = 12,
               outside: Optional[str] = None, radius: int = 23) -> tk.Frame:
        p = self.palette
        scale = self.ui_scale
        surface = bg or p["panel"]
        return RoundedFrame(parent, fill=surface, outside=outside or p["body"],
                            outline=p["outline"], radius=max(10, int(radius * scale)),
                            padx=int(padx * scale), pady=int(pady * scale),
                            border_width=UI_OUTLINE_WIDTH)

    def _section_heading(self, parent, title: str, detail: Optional[str] = None,
                         bottom_pad: int = 9) -> tk.Frame:
        p = self.palette
        row = tk.Frame(parent, bg=p["body"])
        row.pack(fill="x", padx=(int(21 * self.ui_scale), int(23 * self.ui_scale)),
                 pady=(0, int(bottom_pad * self.ui_scale)))
        self._smart_label(row, text=title, bg=p["body"], fg=p["text"],
                 font=self._ui_font(24, "normal")).pack(side="left", anchor="w")
        if detail:
            self._smart_label(row, text=detail, bg=p["body"], fg=p["muted"],
                     font=self._ui_font(9)).pack(side="right", anchor="e", padx=(8, 0))
        return row

    def _value_card(self, parent, title: str, variable: tk.StringVar, *, large: bool = True,
                    width: Optional[int] = None) -> tk.Frame:
        p = self.palette
        card = self._panel(parent, bg=p["panel_alt"], outside=p["panel"],
                           padx=13, pady=10, radius=17)
        if width:
            card.configure(width=int(width * self.ui_scale))
        card.pack(side="left", fill="both", expand=True, padx=(0, int(8 * self.ui_scale)))
        self._smart_label(card, text=title, bg=p["panel_alt"], fg=p["text"],
                 font=self._ui_font(13)).pack(anchor="w")
        numeric_variables = (
            getattr(self, "clicks_var", None),
            getattr(self, "balance_var", None),
            getattr(self, "live_clicks_var", None),
        )
        is_numeric_value = any(variable is candidate for candidate in numeric_variables)
        value_font = (self._number_font(22 if large else 14, "bold")
                      if is_numeric_value else self._ui_font(22 if large else 14, "bold"))
        value_label = self._smart_label(card, textvariable=variable, bg=p["panel_alt"], fg=p["button"],
                               font=value_font, justify="left", anchor="w", wraplength=360)
        value_label.pack(anchor="w", fill="x", pady=(7, 0))
        self._bind_responsive_wrap(value_label, max_width=360, horizontal_inset=28)
        return card

    def _bind_responsive_card_row(self, parent, cards, *, base_threshold: int = 720,
                                  gap: int = 8) -> None:
        """Stack cards on narrow content areas and place them in columns when wide."""
        cards = tuple(cards)
        if not cards:
            return

        def apply(width: Optional[int] = None) -> None:
            try:
                available = int(width if width is not None else parent.winfo_width())
                narrow = available < int(base_threshold * self.ui_scale)
                scaled_gap = max(3, int(gap * self.ui_scale))
                for index, card in enumerate(cards):
                    if narrow:
                        card.pack_configure(
                            side="top", fill="x", expand=False,
                            padx=(0, 0),
                            pady=(0, scaled_gap if index < len(cards) - 1 else 0),
                        )
                    else:
                        card.pack_configure(
                            side="left", fill="both", expand=True,
                            padx=(0, scaled_gap), pady=(0, 0),
                        )
            except tk.TclError:
                return

        parent.bind("<Configure>", lambda event: apply(event.width), add="+")
        parent.after_idle(apply)

    def _bind_responsive_wrap(self, label: tk.Label, *, max_width: int = 690,
                              horizontal_inset: int = 28) -> None:
        """Keep explanatory labels inside their current card instead of overflowing it."""
        parent = label.master

        def apply(width: Optional[int] = None) -> None:
            try:
                available = int(width if width is not None else parent.winfo_width())
                available -= int(horizontal_inset * self.ui_scale)
                label.configure(wraplength=max(110, min(
                    int(max_width * self.ui_scale), available
                )))
            except tk.TclError:
                return

        parent.bind("<Configure>", lambda event: apply(event.width), add="+")
        parent.after_idle(apply)

    def _label(self, parent, text: str, *, bg: Optional[str] = None, fg: Optional[str] = None,
               size: int = 10, weight: str = "normal", **kwargs):
        return self._smart_label(parent, text=text, bg=bg or self.palette["panel"],
                        fg=fg or self.palette["text"], font=self._ui_font(size, weight), **kwargs)

    def _build_sidebar(self, parent: tk.Frame) -> None:
        p = self.palette
        scale = self.ui_scale
        # Use the full Companion logo supplied in assets(1).zip; the PNG already
        # contains the word Companion, so no extra text label is drawn beneath it.
        logo_holder = tk.Frame(parent, bg=p["sidebar"], height=int(156 * scale))
        logo_holder.pack(fill="x")
        logo_holder.pack_propagate(False)
        try:
            logo = load_companion_photo("WuwaTappoCompanionLogo.png")
            if logo.width() > 250:
                logo = logo.subsample(3, 3)
            self.logo_image = logo
            tk.Label(logo_holder, image=self.logo_image, bg=p["sidebar"], bd=0).pack(
                anchor="center", pady=(int(5 * scale), 0)
            )
        except (OSError, tk.TclError):
            self._smart_label(
                logo_holder, text="Wuwa Tappo Companion", bg=p["sidebar"], fg=p["accent"],
                font=self._ui_font(16, "bold"), justify="center",
            ).pack(expand=True, anchor="center")

        nav = tk.Frame(parent, bg=p["sidebar"])
        nav.pack(fill="x", pady=int(10 * scale))
        self.nav_buttons: dict[str, RoundedButton] = {}
        entries = (
            ("home", "Главная"),
            ("auto", "Авто"),
            ("settings", "Настройки"),
            ("logs", "Логи"),
        )
        for page, label in entries:
            btn = RoundedButton(
                nav, text=label, image=self._nav_icon(page, False), compound="left",
                anchor="w", command=lambda p=page: self._show_page(p),
                bg=p["sidebar"], fg=p["button_text"], activebackground=p["sidebar"],
                activeforeground=p["button_text"], outside=p["sidebar"], outline=p["sidebar"],
                radius=max(12, int(14 * scale)),
                padx=int(18 * scale), pady=int(11 * scale), cursor="hand2",
                font=self._ui_font(14),
            )
            btn.pack(fill="x", padx=int(5 * scale), pady=(int(2 * scale), int(29 * scale)))
            self.nav_buttons[page] = btn
        tk.Frame(parent, bg=p["sidebar"]).pack(fill="both", expand=True)
        self._smart_label(parent, text=f"v{VERSION}", bg=p["sidebar"], fg=p["accent"],
                 font=self._ui_font(9)).pack(side="bottom", anchor="w", padx=18, pady=14)

    def _build_topbar(self, parent: tk.Frame) -> None:
        p = self.palette
        scale = self.ui_scale
        bar = tk.Frame(parent, bg=p["header"], height=int(108 * scale))
        bar.pack(fill="x")
        bar.pack_propagate(False)
        left = tk.Frame(bar, bg=p["header"])
        left.pack(side="left", padx=int(18 * scale), pady=int(11 * scale))
        self._smart_label(left, text=f"Автомасштаб · {round(self.ui_scale * 100)}%  (85–125%)",
                 bg=p["header"], fg=p["muted"], font=self._ui_font(9)).pack(anchor="w")
        controls = tk.Frame(bar, bg=p["header"])
        controls.pack(side="right", padx=int(21 * scale), pady=int(15 * scale))
        # The three supplied window icons are real window controls: minimize,
        # maximize/restore, and close. The middle control must never toggle
        # always-on-top; that was the old and misleading behavior.
        self._header_button(controls, "—", self.root.iconify, width=58)
        self._header_button(controls, "◇", self._toggle_maximize, width=58)
        self._header_button(controls, "✕", self.close, width=58)

    def _header_button(self, parent, text, command, width=44):
        p = self.palette
        diameter = max(32, int(width * self.ui_scale))
        icon_key = {"+": "plus", "−": "minus", "—": "minimize",
                    "◇": "maximize", "✕": "close"}.get(text)
        canvas = tk.Canvas(parent, width=diameter, height=diameter, bg=p["header"],
                           bd=0, highlightthickness=0, cursor="hand2", takefocus=True)
        if icon_key:
            image = self._toolbar_icon(icon_key)
            if image.width() != diameter:
                from fractions import Fraction
                ratio = Fraction(diameter, image.width()).limit_denominator(10)
                image = image.zoom(ratio.numerator, ratio.numerator).subsample(
                    ratio.denominator, ratio.denominator
                )
            canvas.create_image(diameter / 2, diameter / 2, image=image)
            canvas._icon_ref = image
        canvas.bind("<Button-1>", lambda _event: command())
        canvas.bind("<Key-Return>", lambda _event: command())
        canvas.bind("<Key-space>", lambda _event: command())
        canvas.pack(side="left", padx=int(10 * self.ui_scale))
        return canvas

    def _build_home_page(self, page: tk.Frame) -> None:
        p = self.palette
        scale = self.ui_scale
        self._section_heading(page, "Главная", "Обзор состояния и статистики")

        clicks_panel = self._panel(page, padx=15, pady=12)
        clicks_panel.pack(fill="x", pady=(0, int(12 * scale)))
        row = tk.Frame(clicks_panel, bg=p["panel"])
        row.pack(fill="x")
        left = self._value_card(row, "Клики", self.clicks_var)
        right = self._value_card(row, "Никнейм", self.profile_var, large=False)
        self._bind_responsive_card_row(row, (left, right), base_threshold=720)
        updated_label = self._smart_label(clicks_panel, textvariable=self.updated_var, bg=p["panel"], fg=p["muted"],
                 font=self._ui_font(9))
        updated_label.pack(anchor="w", pady=(8, 0))
        self._bind_responsive_wrap(updated_label, max_width=690)

        live = self._panel(page, padx=15, pady=13)
        live.pack(fill="x", pady=(0, int(12 * scale)))
        self._smart_label(live, text="Баланс и сундуки", bg=p["panel"], fg=p["text"],
                 font=self._ui_font(20)).pack(anchor="w", pady=(0, 8))
        first = tk.Frame(live, bg=p["panel"])
        first.pack(fill="x")
        first_cards = (
            self._value_card(first, "Баланс", self.balance_var),
            self._value_card(first, "Клики в Tappo", self.live_clicks_var),
        )
        self._bind_responsive_card_row(first, first_cards, base_threshold=720)
        synced_label = self._smart_label(live, textvariable=self.synced_clicks_var, bg=p["panel"], fg=p["muted"],
                                font=self._ui_font(9))
        synced_label.pack(anchor="w", pady=(6, 9))
        self._bind_responsive_wrap(synced_label, max_width=690)
        second = tk.Frame(live, bg=p["panel"])
        second.pack(fill="x")
        second_cards = (
            self._value_card(second, "Верхний сундук", self.upper_chest_var, large=False),
            self._value_card(second, "Нижний сундук", self.lower_chest_var, large=False),
        )
        self._bind_responsive_card_row(second, second_cards, base_threshold=720)
        cdp_updated_label = self._smart_label(live, textvariable=self.cdp_updated_var, bg=p["panel"], fg=p["muted"],
                                     font=self._ui_font(9))
        cdp_updated_label.pack(anchor="w", pady=(8, 0))
        self._bind_responsive_wrap(cdp_updated_label, max_width=690)

        launch = self._panel(page, padx=15, pady=13)
        launch.pack(fill="x", pady=(0, int(14 * scale)))
        self._smart_label(launch, text="Подключение к оригинальному Tappo", bg=p["panel"], fg=p["text"],
                 font=self._ui_font(18)).pack(anchor="w")
        launch_row = tk.Frame(launch, bg=p["panel"])
        launch_row.pack(fill="x", pady=(10, 5))
        self.launch_tappo_button = RoundedButton(
            launch_row, text="Запустить Wuwa Tappo", command=self.launch_tappo,
            bg=p["accent"], fg=p["button"], activebackground=p["accent_edge"], outside=p["panel"],
            outline=p["selection_outline"], radius=12,
            disabledbackground=p["panel_alt"], disabledforeground=p["muted"],
            disabledoutline=p["outline"],
            padx=int(14 * scale), pady=int(9 * scale), font=self._ui_font(10, "bold"), cursor="hand2")
        self.launch_tappo_button.pack(side="left", fill="x", expand=True)
        self.select_tappo_button = RoundedButton(
            launch_row, text="Выбрать файл…", command=self.choose_tappo_executable,
            bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["panel"], outline=p["outline"], radius=12,
            padx=int(11 * scale), pady=int(9 * scale), font=self._ui_font(9), cursor="hand2")
        self.select_tappo_button.pack(side="left", padx=(int(8 * scale), 0))
        self.legacy_cleanup_button = RoundedButton(
            launch_row, text="Проверить зависшую запись CDP", command=self.cleanup_legacy_cdp_setup,
            bg=p["panel_alt"], fg=p["warning"], activebackground=p["accent"], outside=p["panel"], outline=p["outline"], radius=12,
            padx=int(8 * scale), pady=int(9 * scale), font=self._ui_font(8), cursor="hand2")
        launch_hint = self._smart_label(
            launch, text="Для баланса и таймеров запускай Tappo этой кнопкой. Windows может запросить UAC.",
            bg=p["panel"], fg=p["muted"], font=self._ui_font(9), wraplength=690,
            justify="left", anchor="w")
        launch_hint.pack(anchor="w", fill="x", pady=(5, 0))
        self._bind_responsive_wrap(launch_hint, max_width=690)
        cdp_hint = self._smart_label(
            launch, text="CDP работает локально, но без отдельной фильтрации другие программы на этом компьютере потенциально могут обратиться к его порту.",
            bg=p["panel"], fg=p["muted"], font=self._ui_font(8), wraplength=690,
            justify="left", anchor="w")
        cdp_hint.pack(anchor="w", fill="x", pady=(3, 0))
        self._bind_responsive_wrap(cdp_hint, max_width=690)
        cdp_status_label = self._smart_label(
            launch, textvariable=self.cdp_status_var, bg=p["panel"], fg=p["text"],
            font=self._ui_font(9, "bold"), wraplength=690, justify="left", anchor="w")
        cdp_status_label.pack(anchor="w", fill="x", pady=(8, 0))
        self._bind_responsive_wrap(cdp_status_label, max_width=690)

    def _build_auto_page(self, page: tk.Frame) -> None:
        p = self.palette
        scale = self.ui_scale
        self._section_heading(page, "Авто", "Управление автофармом и автокликером", bottom_pad=3)
        intro = self._panel(page, padx=15, pady=12)
        intro.pack(fill="x", pady=(0, int(12 * scale)))
        intro_label = self._smart_label(
            intro, text="Выбери, какие задачи Companion должен выполнять. Режим можно менять перед каждым запуском.",
            bg=p["panel"], fg=p["text"], font=self._ui_font(11), wraplength=660,
            justify="left", anchor="w")
        intro_label.pack(anchor="w", fill="x")
        self._bind_responsive_wrap(intro_label, max_width=660)
        modes = self._panel(page, padx=13, pady=12)
        modes.pack(fill="x", pady=(0, int(12 * scale)))
        self._smart_label(modes, text="Режим работы", bg=p["panel"], fg=p["text"],
                 font=self._ui_font(17)).pack(anchor="w", pady=(0, 8))
        mode_options = (
            (MODE_BOTH, "Автофарм + автокликер", "Сундуки и клики одновременно", "Обе задачи работают вместе"),
            (MODE_FARM_ONLY, "Только автофарм", "Сбор сундуков без движения курсора", "Курсор остаётся свободен"),
            (MODE_CLICKER_ONLY, "Только автокликер", "Накопление кликов без открытия сундуков", "Сундуки не открываются"),
        )
        self.mode_buttons = []
        self.mode_card_frames = {}
        mode_grid = tk.Frame(modes, bg=p["panel"])
        mode_grid.pack(fill="x", padx=int(28 * scale))
        mode_columns = []
        for value, title, description, detail in mode_options:
            column = tk.Frame(mode_grid, bg=p["panel"], padx=int(4 * scale))
            column.pack(side="left", fill="both", expand=True)
            mode_columns.append(column)
            selected_mode = value == self.mode_var.get()
            pill_fill = p["accent"] if selected_mode else p["panel_alt"]
            selection_outline = p.get("selection_outline", p["button"])
            pill = RoundedButton(
                column, text=title,
                command=lambda selected=value: (self.mode_var.set(selected), self._on_mode_change()),
                bg=pill_fill, fg=p["button"] if selected_mode else p["text"],
                outside=p["panel"], activebackground=p["accent_edge"], activeforeground=p["button"],
                font=self._ui_font(9, "bold"), padx=int(8 * scale), pady=int(9 * scale),
                radius=max(12, int(15 * scale)),
                outline=selection_outline if selected_mode else p["outline"])
            pill.pack(fill="x", pady=(0, int(7 * scale)))
            radio = pill
            detail_fill = p["accent"] if selected_mode else p["panel_alt"]
            detail_card = RoundedFrame(
                column, fill=detail_fill, outside=p["panel"],
                outline=selection_outline if selected_mode else p["outline"],
                radius=max(12, int(17 * scale)),
                padx=int(9 * scale), pady=int(11 * scale))
            detail_card.pack(fill="both", expand=True)
            description_label = self._smart_label(
                detail_card, text=description, bg=detail_fill, fg=p["text"],
                font=self._ui_font(9), wraplength=int(195 * scale), justify="center")
            description_label.pack(fill="x", expand=True)
            detail_hint = self._smart_label(
                detail_card, text=detail, bg=detail_fill,
                fg=p["text"] if selected_mode else p["muted"],
                font=self._ui_font(8), wraplength=int(195 * scale), justify="center")
            detail_hint._mode_unselected_fg = p["muted"]
            detail_hint.pack(fill="x", pady=(6, 0))
            self._bind_responsive_wrap(
                description_label, max_width=195, horizontal_inset=24)
            self._bind_responsive_wrap(
                detail_hint, max_width=195, horizontal_inset=24)
            self.mode_buttons.append(radio)
            self.mode_card_frames[value] = (pill, detail_card, radio)
        self._bind_responsive_card_row(mode_grid, mode_columns, base_threshold=930, gap=9)
        mode_hint_label = self._smart_label(modes, textvariable=self.mode_hint_var, bg=p["panel"], fg=p["muted"],
                                   font=self._ui_font(9), wraplength=690, justify="left", anchor="w")
        mode_hint_label.pack(anchor="w", fill="x", pady=(8, 0))
        self._bind_responsive_wrap(mode_hint_label, max_width=690)

        controls = self._panel(page, padx=15, pady=13)
        controls.pack(fill="x", pady=(0, int(12 * scale)))
        self._smart_label(controls, text="Точка и интервал", bg=p["panel"], fg=p["text"],
                 font=self._ui_font(17)).pack(anchor="w", pady=(0, 9))
        target_area = tk.Frame(controls, bg=p["panel"])
        target_area.pack(fill="x", pady=(0, 8))
        target_left = RoundedFrame(target_area, fill=p["panel_alt"], outside=p["panel"],
                                   outline=p["outline"], radius=11, padx=10, pady=8)
        target_left.pack(side="left", fill="both", expand=True, padx=(0, 7))
        self._smart_label(target_left, text="Точка", bg=p["panel_alt"], fg=p["text"],
                 font=self._ui_font(10)).pack(anchor="w")
        target_entry_shell = RoundedFrame(
            target_left, fill=p["entry"], outside=p["panel_alt"],
            outline=p["outline"], radius=9, padx=8, pady=5)
        target_entry_shell.pack(fill="x", pady=(6, 0))
        self.target_display_label = self._smart_label(
            target_entry_shell, textvariable=self.target_var,
            bg=p["entry"], fg=p["text"], font=self._number_font(9),
            wraplength=max(150, int(320 * scale)), justify="left", anchor="w")
        self.target_display_label.pack(fill="x", expand=True, padx=3, pady=2)
        target_entry_shell.bind(
            "<Configure>",
            lambda event: self.target_display_label.configure(
                wraplength=max(120, event.width - int(24 * scale))),
            add="+",
        )
        target_actions = tk.Frame(target_area, bg=p["panel"])
        target_actions.pack(side="right", fill="y")
        self.target_select_button = RoundedButton(
            target_actions, text="Выбрать", command=self.choose_target,
            bg=p["accent"], fg=p["button"], activebackground=p["accent_edge"], outside=p["panel"], outline=p["selection_outline"], radius=12,
            disabledbackground=p["panel_alt"], disabledforeground=p["muted"],
            disabledoutline=p["outline"],
            font=self._ui_font(9, "bold"), padx=10, pady=7, cursor="hand2")
        self.target_select_button.pack(fill="x", pady=(0, 5))
        self.target_clear_button = RoundedButton(
            target_actions, text="Сбросить", command=self.clear_target,
            bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["panel"], outline=p["outline"], radius=12,
            disabledbackground=p["panel_alt"], disabledforeground=p["muted"],
            disabledoutline=p["outline"],
            font=self._ui_font(9), padx=10, pady=7, cursor="hand2")
        self.target_clear_button.pack(fill="x")

        interval_row = tk.Frame(controls, bg=p["panel"])
        interval_row.pack(fill="x")
        interval_box = RoundedFrame(interval_row, fill=p["panel_alt"], outside=p["panel"],
                                    outline=p["outline"], radius=11, padx=10, pady=8)
        interval_box.pack(side="left", fill="both", expand=True, padx=(0, 7))
        self._smart_label(interval_box, text="Интервал (мс)", bg=p["panel_alt"], fg=p["text"],
                 font=self._ui_font(10)).pack(anchor="w")
        interval_entry_shell = RoundedFrame(
            interval_box, fill=p["entry"], outside=p["panel_alt"],
            outline=p["outline"], radius=9, padx=8, pady=5)
        interval_entry_shell.pack(fill="x", expand=True, pady=(6, 0))
        validate_interval = (self.root.register(
            lambda proposed: proposed == "" or proposed.isdigit()
        ), "%P")
        self.interval_entry = ttk.Entry(
            interval_entry_shell, textvariable=self.interval_var, width=10,
            justify="center", style="Companion.TEntry", validate="key",
            validatecommand=validate_interval)
        self.interval_entry.pack(fill="x", expand=True, padx=2, pady=2)
        self._smart_label(interval_box, text="100 мс ≈ 10 кликов/с", bg=p["panel_alt"], fg=p["muted"],
                 font=self._ui_font(8)).pack(anchor="w", pady=(4, 0))
        info = RoundedFrame(interval_row, fill=p["panel_alt"], outside=p["panel"],
                            outline=p["outline"], radius=11, padx=10, pady=8)
        info.pack(side="left", fill="both", expand=True)
        self._smart_label(info, text="Глобальная остановка", bg=p["panel_alt"], fg=p["text"],
                 font=self._ui_font(10)).pack(anchor="w")
        self._smart_label(info, textvariable=self.hotkey_summary_var, bg=p["panel_alt"], fg=p["button"],
                 font=self._ui_font(13, "bold")).pack(anchor="w", pady=(7, 0))

        state = self._panel(page, padx=15, pady=12)
        state.pack(fill="x", pady=(0, int(10 * scale)))
        self._smart_label(state, text="Состояние", bg=p["panel"], fg=p["text"],
                 font=self._ui_font(16)).pack(anchor="w")
        self._smart_label(state, textvariable=self.status_var, bg=p["panel"], fg=p["text"],
                 font=self._ui_font(10, "bold")).pack(anchor="w", pady=(8, 2))
        self._smart_label(state, textvariable=self.session_count_var, bg=p["panel"], fg=p["muted"],
                 font=self._ui_font(9), numeric_font=False).pack(anchor="w")
        state_chest_label = self._smart_label(
            state, textvariable=self.chest_auto_status_var, bg=p["panel"], fg=p["muted"],
            font=self._ui_font(9), wraplength=690, justify="left", anchor="w")
        state_chest_label.pack(anchor="w", fill="x", pady=(5, 0))
        self._bind_responsive_wrap(state_chest_label, max_width=690)
        state_help_label = self._smart_label(
            state, text="Автофарм не двигает курсор. Автокликер использует выбранную точку или CDP; активное окно Tappo не требуется.",
            bg=p["panel"], fg=p["muted"], font=self._ui_font(8), wraplength=690,
            justify="left", anchor="w")
        state_help_label.pack(anchor="w", fill="x", pady=(7, 0))
        self._bind_responsive_wrap(state_help_label, max_width=690)

    def _setting_row(self, parent, title: str, description: str = "",
                     right_control_width: int = 115) -> tk.Frame:
        """Create a setting row with isolated text and control columns."""
        p = self.palette
        scale = self.ui_scale
        row = RoundedFrame(parent, fill=p["panel_alt"], outside=p["body"],
                           outline=p["outline"], radius=max(16, int(22 * scale)),
                           padx=int(12 * scale), pady=int(8 * scale),
                           border_width=UI_OUTLINE_WIDTH)
        row.pack(fill="x", pady=int(4 * scale))

        layout = tk.Frame(row, bg=p["panel_alt"])
        layout.pack(fill="both", expand=True)
        control_width = max(76, int(right_control_width * scale))
        layout.grid_columnconfigure(0, weight=1, minsize=80)
        layout.grid_columnconfigure(1, weight=0, minsize=control_width)
        layout.grid_rowconfigure(0, weight=1)

        text_box = tk.Frame(layout, bg=p["panel_alt"])
        text_box.grid(row=0, column=0, sticky="nsew",
                      padx=(int(8 * scale), int(10 * scale)), pady=int(2 * scale))
        control_box = tk.Frame(layout, bg=p["panel_alt"])
        control_box.grid(row=0, column=1, sticky="nsew",
                         padx=(int(4 * scale), int(2 * scale)), pady=int(2 * scale))
        row.control_box = control_box
        row.text_box = text_box

        title_label = self._smart_label(
            text_box, text=title, bg=p["panel_alt"], fg=p["text"],
            font=self._ui_font(12), justify="left", anchor="w")
        title_label.pack(anchor="w", fill="x")
        description_label = None
        if description:
            description_label = self._smart_label(
                text_box, text=description, bg=p["panel_alt"], fg=p["muted"],
                font=self._ui_font(8), justify="left", anchor="w")
            description_label.pack(anchor="w", fill="x", pady=(3, 0))

        def update_wrap(_event=None):
            try:
                available = max(80, text_box.winfo_width() - int(6 * scale))
                title_label.configure(wraplength=available)
                if description_label is not None:
                    description_label.configure(wraplength=available)
            except tk.TclError:
                pass
        text_box.bind("<Configure>", update_wrap, add="+")
        row.bind("<Configure>", lambda _event: text_box.after_idle(update_wrap), add="+")
        row.after_idle(update_wrap)
        return row

    def _make_switch(self, parent, variable: tk.BooleanVar, command) -> tk.Canvas:
        """Draw an accessible native ON/OFF pill; no PNG switch assets."""
        scale = self.ui_scale
        width = max(92, int(112 * scale))
        height = max(36, int(44 * scale))
        canvas = tk.Canvas(parent, width=width, height=height,
                           bg=self.palette["panel_alt"], bd=0, highlightthickness=0,
                           cursor="hand2", takefocus=True)
        state = {"hover": False}

        def redraw(_event=None):
            if not canvas.winfo_exists():
                return
            canvas.delete("all")
            w = max(1, canvas.winfo_width())
            h = max(1, canvas.winfo_height())
            enabled = bool(variable.get())
            p = self.palette
            inset = UI_OUTLINE_WIDTH / 2 + 0.5
            left, top, right, bottom = inset, inset, w - inset, h - inset
            radius = (bottom - top) / 2
            track_fill = p["accent"] if enabled else p["panel_alt"]
            track_outline = p["selection_outline"] if enabled else p["outline"]
            # Three touching native primitives create a true capsule without
            # PNG assets, diagonal joins or antialiasing gaps at the corners.
            canvas.create_rectangle(left + radius, top, right - radius, bottom,
                                   fill=track_fill, outline="", tags="track")
            canvas.create_oval(left, top, left + 2 * radius, bottom,
                               fill=track_fill, outline="", tags="track")
            canvas.create_oval(right - 2 * radius, top, right, bottom,
                               fill=track_fill, outline="", tags="track")
            canvas.create_line(left + radius, top, right - radius, top,
                               fill=track_outline, width=UI_OUTLINE_WIDTH)
            canvas.create_line(left + radius, bottom, right - radius, bottom,
                               fill=track_outline, width=UI_OUTLINE_WIDTH)
            canvas.create_arc(left, top, left + 2 * radius, bottom,
                              start=90, extent=180, style="arc", outline=track_outline,
                              width=UI_OUTLINE_WIDTH)
            canvas.create_arc(right - 2 * radius, top, right, bottom,
                              start=270, extent=180, style="arc", outline=track_outline,
                              width=UI_OUTLINE_WIDTH)
            knob_r = max(10.0, (bottom - top) * 0.34)
            knob_x = right - radius if enabled else left + radius
            knob_y = h / 2
            canvas.create_oval(knob_x - knob_r, knob_y - knob_r,
                               knob_x + knob_r, knob_y + knob_r,
                               fill=p["button"], outline=track_outline,
                               width=UI_OUTLINE_WIDTH)
            label_x = left + (right - left) * (0.72 if not enabled else 0.28)
            canvas.create_text(label_x, h / 2, text=self._t(switch_state_label(enabled)),
                               fill=p["button"], font=self._ui_font(8, "bold"),
                               anchor="center")

        def toggle(_event=None):
            variable.set(not bool(variable.get()))
            command()
            return "break"

        trace_id = variable.trace_add("write", lambda *_: redraw())
        def release_trace(event):
            if event.widget is canvas:
                try:
                    variable.trace_remove("write", trace_id)
                except (tk.TclError, AttributeError):
                    pass
        canvas.bind("<Destroy>", release_trace, add="+")
        canvas.bind("<Configure>", redraw, add="+")
        canvas.bind("<Button-1>", toggle)
        canvas.bind("<Key-Return>", toggle)
        canvas.bind("<Key-space>", toggle)
        canvas.bind("<Enter>", lambda _event: (state.__setitem__("hover", True), redraw()))
        canvas.bind("<Leave>", lambda _event: (state.__setitem__("hover", False), redraw()))
        # The switch track already supplies a visible rounded focus target;
        # avoid Tk's square one-pixel focus rectangle around the Canvas.
        canvas.after_idle(redraw)
        return canvas

    def _build_settings_page(self, page: tk.Frame) -> None:
        p = self.palette
        self._section_heading(page, "Настройки", "Параметры Companion", bottom_pad=18)

        hotkey = self._setting_row(
            page, "Горячая клавиша остановки фарма",
            "Выбери клавишу или сочетание Ctrl/Alt/Shift. «По умолчанию» возвращает End.",
            right_control_width=205,
        )
        hotkey_actions = tk.Frame(hotkey.control_box, bg=p["panel_alt"])
        hotkey_actions.pack(anchor="e", pady=2)
        self.hotkey_reset_button = RoundedButton(
            hotkey_actions, text="По умолчанию", command=self._reset_hotkey,
            bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["panel_alt"],
            outline=p["outline"], radius=12, padx=9, pady=7, cursor="hand2",
            font=self._ui_font(8, "bold"))
        self.hotkey_reset_button.pack(side="left", padx=(0, 6))
        self.hotkey_button = RoundedButton(
            hotkey_actions, textvariable=self.hotkey_display_var, command=self._choose_hotkey,
            bg=p["accent"], fg=p["button"], activebackground=p["accent_edge"], outside=p["panel_alt"],
            outline=p["selection_outline"], radius=12, padx=16, pady=7, cursor="hand2",
            font=self._ui_font(10, "bold"), number_font=self._number_font(10, "bold"))
        self.hotkey_button.pack(side="left")

        scale_row = self._setting_row(
            page, "Автомасштаб интерфейса",
            "Размер элементов автоматически подстраивается под окно в диапазоне 85–125%.",
            right_control_width=92,
        )
        self.auto_scale_value_label = self._smart_label(
            scale_row.control_box, text=f"{round(self.ui_scale * 100)}%",
            bg=p["panel_alt"], fg=p["button"], font=self._number_font(11, "bold"),
        )
        self.auto_scale_value_label.pack(anchor="e", padx=(4, 4), pady=2)

        row = self._setting_row(page, "Запускать Companion вместе с Windows",
                                "Добавляет Companion в Автозагрузку Windows.", right_control_width=118)
        self.autostart_check = self._make_switch(row.control_box, self.autostart_var, self._on_autostart_change)
        self.autostart_check.pack(anchor="e", padx=(0, 2), pady=2)

        row = self._setting_row(page, "Автоматически запускать выбранный режим",
                                "После авторизации в Tappo включит последний выбранный режим.", right_control_width=118)
        self.auto_farm_switch = self._make_switch(row.control_box, self.auto_farm_on_start_var,
                                                   self._on_auto_farm_start_change)
        self.auto_farm_switch.pack(anchor="e", padx=(0, 2), pady=2)

        language = self._setting_row(page, "Язык интерфейса", "Сейчас доступен русский язык.",
                                     right_control_width=190)
        language_combo_shell = RoundedFrame(
            language.control_box, fill=p["panel_alt"], outside=p["panel_alt"],
            outline=p["outline"], radius=10, padx=7, pady=5)
        language_combo_shell.pack(fill="x", expand=True, padx=(0, 0), pady=3)
        self.language_combo = ttk.Combobox(
            language_combo_shell, textvariable=self.language_var,
            values=("Русский", "English"), state="readonly", width=14)
        self.language_combo.pack(fill="x", expand=True, padx=2, pady=1)
        self._style_combobox_popup(self.language_combo)
        self.language_combo.bind("<<ComboboxSelected>>", self._on_language_change)
        # ttk.Combobox changes readonly values on wheel by default; keep the
        # language stable unless the user explicitly opens the dropdown.
        self.language_combo.bind("<MouseWheel>", lambda _event: "break")
        self.language_combo.bind("<Button-4>", lambda _event: "break")
        self.language_combo.bind("<Button-5>", lambda _event: "break")

        tappo = self._setting_row(page, "Путь к WuwaTappo.exe",
                                  "Исполняемый файл оригинального Tappo", right_control_width=205)
        path_controls = tk.Frame(tappo.control_box, bg=p["panel_alt"], height=int(96 * self.ui_scale))
        path_controls.pack(fill="x", expand=True, padx=(0, 0), pady=(2, 2))
        path_controls.pack_propagate(False)
        RoundedButton(path_controls, text="Выбрать файл…", command=self.choose_tappo_executable,
                      bg=p["accent"], fg=p["button"], activebackground=p["accent_edge"],
                      outside=p["panel_alt"], outline=p["selection_outline"], radius=12,
                      font=self._ui_font(9), padx=10, pady=6, cursor="hand2").pack(
                          anchor="e", fill="x")
        self.tappo_path_label = self._smart_label(
            path_controls, text=self.tappo_exe_path or "Файл ещё не выбран",
            bg=p["panel_alt"], fg=p["muted"], font=self._ui_font(8),
            wraplength=max(100, int(180 * self.ui_scale)), justify="right", anchor="e")
        self.tappo_path_label.pack(anchor="e", fill="x", pady=(4, 0))
        path_controls.bind("<Configure>", lambda e: self.tappo_path_label.configure(
            wraplength=max(100, e.width - int(8 * self.ui_scale))), add="+")

        update_row = self._setting_row(
            page, "Обновления Companion",
            "Проверяет стабильные релизы GitHub и показывает состояние загрузки.",
            right_control_width=180,
        )
        update_controls = tk.Frame(update_row.control_box, bg=p["panel_alt"])
        update_controls.pack(fill="x", expand=True, padx=(0, 0), pady=2)
        self.manual_update_button = RoundedButton(
            update_controls, text="Проверить обновления", command=self._manual_update_check,
            bg=p["accent"], fg=p["button"], activebackground=p["accent_edge"],
            outside=p["panel_alt"], outline=p["selection_outline"], radius=12,
            padx=10, pady=7, font=self._ui_font(8, "bold"), cursor="hand2")
        self.manual_update_button.pack(fill="x", expand=True)
        self.restart_companion_button = RoundedButton(
            update_controls, text=self._t("Перезагрузить компаньона"),
            command=self._restart_companion,
            bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"],
            outside=p["panel_alt"], outline=p["outline"], radius=12,
            padx=10, pady=7, font=self._ui_font(8, "bold"), cursor="hand2")
        self.restart_companion_button.pack(fill="x", expand=True, pady=(4, 0))
        self.update_check_status_label = self._smart_label(
            update_controls, textvariable=self.update_check_status_var,
            bg=p["panel_alt"], fg=p["muted"], font=self._ui_font(7),
            wraplength=max(115, int(170 * self.ui_scale)), justify="right", anchor="e")
        self.update_check_status_label.pack(fill="x", pady=(4, 0))
        update_controls.bind("<Configure>", lambda e: self.update_check_status_label.configure(
            wraplength=max(100, e.width - int(6 * self.ui_scale))), add="+")

        auto_update_row = self._setting_row(
            page, "Автоматически устанавливать обновления",
            "По умолчанию Companion только проверяет обновления. Автоустановка включается вручную и требует подтверждённого запуска установщика.",
            right_control_width=136,
        )
        self.auto_install_updates_switch = self._make_switch(
            auto_update_row.control_box, self.auto_install_updates_var,
            self._on_auto_update_setting_change,
        )
        self.auto_install_updates_switch.pack(anchor="e", pady=2)

        safety = self._panel(page, padx=13, pady=11)
        safety.pack(fill="x", pady=(10, 0))
        self._smart_label(safety, text="Подключение и безопасность", bg=p["panel"], fg=p["text"],
                 font=self._ui_font(15)).pack(anchor="w")
        safety_privacy = self._smart_label(safety, text="CDP-порт временный и локальный. Пока Tappo открыт, другие программы на этом компьютере потенциально могут обратиться к нему: отдельной фильтрации приложений в этой версии пока нет.",
                                  bg=p["panel"], fg=p["muted"], font=self._ui_font(8), wraplength=660,
                                  justify="left", anchor="w")
        safety_privacy.pack(anchor="w", fill="x", pady=(5, 8))
        self._bind_responsive_wrap(safety_privacy, max_width=690, horizontal_inset=10)
        safety_cleanup = self._smart_label(safety, text="Очистка удаляет только зависшую старую запись CDP после сбоя и доступна при полностью закрытом Tappo. Путь к WuwaTappo.exe и остальные настройки Companion сохраняются.",
                                  bg=p["panel"], fg=p["muted"], font=self._ui_font(8), wraplength=660,
                                  justify="left", anchor="w")
        safety_cleanup.pack(anchor="w", fill="x", pady=(5, 8))
        self._bind_responsive_wrap(safety_cleanup, max_width=690, horizontal_inset=10)
        self.legacy_cleanup_button_settings = RoundedButton(
            safety, text="Проверить и очистить зависшую запись CDP",
            command=self.cleanup_legacy_cdp_setup, bg=p["panel_alt"], fg=p["warning"],
            activebackground=p["accent"], outside=p["panel"], outline=p["outline"], radius=12, padx=10, pady=7,
            font=self._ui_font(9), cursor="hand2")
        self.legacy_cleanup_button_settings.pack(anchor="w")

    def _build_logs_page(self, page: tk.Frame) -> None:
        p = self.palette
        self._section_heading(page, "Логи", "Диагностика запуска и работы Companion")
        toolbar = tk.Frame(page, bg=p["body"])
        toolbar.pack(fill="x", pady=(0, 9))
        RoundedButton(toolbar, text="Обновить", command=self._refresh_log_page,
                  bg=p["accent"], fg=p["button"], activebackground=p["accent_edge"], outside=p["body"],
                  outline=p["selection_outline"], radius=12, padx=12, pady=6, font=self._ui_font(9), cursor="hand2").pack(side="left")
        RoundedButton(toolbar, text="Копировать всё", command=self._copy_all_logs,
                  bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["body"],
                  outline=p["outline"], radius=12, padx=12, pady=6, font=self._ui_font(9), cursor="hand2").pack(side="left", padx=(7, 0))
        RoundedButton(toolbar, text="Копировать выделенное", command=self._copy_selected_logs,
                  bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["body"],
                  outline=p["outline"], radius=12, padx=10, pady=6, font=self._ui_font(8), cursor="hand2").pack(side="left", padx=(7, 0))
        RoundedButton(toolbar, text="Открыть папку логов", command=self._open_log_folder,
                  bg=p["panel_alt"], fg=p["text"], activebackground=p["accent"], outside=p["body"],
                  outline=p["outline"], radius=12, padx=12, pady=7, font=self._ui_font(9), cursor="hand2").pack(side="left", padx=(7, 0))
        panel = self._panel(page, padx=8, pady=8)
        panel.pack(fill="both", expand=True)
        text_shell = RoundedFrame(panel, fill=p["entry"], outside=p["panel"],
                                  outline=p["outline"], radius=13, padx=5, pady=5)
        text_shell.pack(fill="both", expand=True)
        text_frame = tk.Frame(text_shell, bg=p["entry"])
        text_frame.pack(fill="both", expand=True)
        self.log_text_widget = tk.Text(
            text_frame, bg=p["entry"], fg=p["text"], insertbackground=p["text"],
            selectbackground=p["accent"], selectforeground=p["button"],
            relief="flat", bd=0, highlightthickness=0,
            wrap="word", font=("Consolas", max(8, int(9 * self.ui_scale))),
            padx=10, pady=10, height=18, state="disabled", takefocus=True)
        log_scroll = ttk.Scrollbar(
            text_frame, orient="vertical", command=self.log_text_widget.yview,
            style="Companion.Vertical.TScrollbar")
        self.log_text_widget.configure(yscrollcommand=log_scroll.set)
        self.log_text_widget.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")
        self.log_text_widget.bind("<Control-c>", self._copy_selected_logs)
        self.log_text_widget.bind("<Control-C>", self._copy_selected_logs)
        self.log_text_widget.bind("<<Copy>>", self._copy_selected_logs, add="+")
        self.log_text_widget.bind("<Control-Insert>", self._copy_selected_logs)
        self.log_text_widget.bind("<Control-a>", self._select_all_logs)
        self.log_text_widget.bind("<Control-A>", self._select_all_logs)
        self.log_context_menu = tk.Menu(
            self.root, tearoff=0, bg=p["panel_alt"], fg=p["text"],
            activebackground=p["accent"], activeforeground=p["button"],
            relief="flat", bd=0,
        )
        self.log_context_menu.add_command(label=self._t("Копировать выделенное"), command=self._copy_selected_logs)
        self.log_context_menu.add_command(label=self._t("Копировать всё"), command=self._copy_all_logs)
        self.log_context_menu.add_separator()
        self.log_context_menu.add_command(label=self._t("Выделить всё"), command=self._select_all_logs)
        self.log_text_widget.bind("<Button-3>", self._show_log_context_menu)
        self._refresh_log_page()

    def _build_action_footer(self, parent: tk.Frame) -> None:
        p = self.palette
        scale = self.ui_scale
        footer = tk.Frame(parent, bg=p["body"], padx=int(72 * scale), pady=int(8 * scale))
        self.action_footer = footer
        action_shell = RoundedFrame(footer, fill=p["accent"], outside=p["body"],
                                    outline=p["selection_outline"], radius=max(20, int(24 * scale)),
                                    padx=int(24 * scale), pady=int(7 * scale),
                                    border_width=UI_OUTLINE_WIDTH)
        action_shell.pack(fill="x")
        self.start_button = RoundedButton(
            action_shell, text="ЗАПУСТИТЬ АВТОФАРМ + АВТОКЛИКЕР", command=self.start,
            font=self._ui_font(11, "bold"), bg=p["button"], fg=p["button_text"],
            activebackground=p["sidebar"], activeforeground=p["button_text"], outside=p["accent"], outline=p["button"],
            padx=int(14 * scale), pady=int(15 * scale), radius=max(13, int(17 * scale)), cursor="hand2")
        self.start_button.pack(side="left", fill="x", expand=True)
        self.stop_button = RoundedButton(
            action_shell, text="СТОП", command=self.stop, font=self._ui_font(10, "bold"),
            bg=p["panel"], fg=p["text"], activebackground=p["panel_alt"], outside=p["accent"], outline=p["outline"],
            padx=int(52 * scale), pady=int(15 * scale), radius=max(13, int(17 * scale)), cursor="hand2", state="disabled")
        self.stop_button.pack(side="left", padx=(int(32 * scale), 0))
        if self.running:
            self.start_button.configure(state="disabled")
            self.stop_button.configure(state="normal")

    def _show_page(self, name: str) -> None:
        if name not in getattr(self, "pages", {}):
            name = "home"
        self.current_page = name
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True)
        for key, button in self.nav_buttons.items():
            selected = key == name
            button.configure(bg=self.palette["accent"] if selected else self.palette["sidebar"],
                             fg=self.palette["button"] if selected else self.palette["button_text"],
                             image=self._nav_icon(key, selected),
                             activebackground=self.palette["accent"] if selected else self.palette["sidebar"],
                             activeforeground=self.palette["button"] if selected else self.palette["button_text"],
                             outline=self.palette["selection_outline"] if selected else self.palette["sidebar"],
                             font=self._ui_font(14, "bold" if selected else "normal"))
        if name in {"home", "auto"}:
            self.action_footer.pack(fill="x", side="bottom")
        else:
            self.action_footer.pack_forget()
        try:
            self.content_canvas.yview_moveto(0)
            self.root.after_idle(lambda: self.content_canvas.configure(
                scrollregion=self.content_canvas.bbox("all")))
        except tk.TclError:
            pass
        if name == "logs":
            self._refresh_log_page()

    def _refresh_log_page(self) -> None:
        widget = getattr(self, "log_text_widget", None)
        if widget is None:
            return
        try:
            if not widget.winfo_exists():
                return
        except tk.TclError:
            return

        # Cancel a pending refresh before scheduling the next one. While the Logs
        # page is visible it polls the current session, so newly written helper
        # errors appear without requiring a restart or manual refresh click.
        pending = getattr(self, "_log_refresh_after_id", None)
        if pending is not None:
            try:
                self.root.after_cancel(pending)
            except (tk.TclError, AttributeError):
                pass
            self._log_refresh_after_id = None

        paths: list[tuple[str, Path]] = [("companion.log · текущая сессия", launch_log_path())]
        for helper_path, fallback_path in getattr(self, "session_helper_diagnostics", []):
            if helper_path.is_file():
                paths.append((helper_path.name, helper_path))
            # The fallback is useful when elevation/helper startup failed before
            # PowerShell could create its own diagnostic file.
            if fallback_path.is_file():
                paths.append((fallback_path.name + " · резервная запись", fallback_path))

        chunks = []
        for label, path in paths:
            try:
                if path.is_file():
                    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
                    if lines:
                        chunks.append(f"===== {label} =====\n" + "\n".join(lines[-350:]))
            except OSError as exc:
                chunks.append(f"===== {label} =====\nНе удалось прочитать: {exc}")

        content = "\n\n".join(chunks) if chunks else (
            "Ошибок и событий в текущей сессии пока нет. Новые записи появятся здесь автоматически."
        )

        # Refresh the text without throwing the reader back to the first line.
        # If the reader was already at the bottom, keep following new entries;
        # otherwise restore the exact top-visible text index.
        previous_top = None
        was_at_bottom = False
        try:
            previous_top = widget.index("@0,0")
        except (tk.TclError, AttributeError):
            pass
        try:
            view = widget.yview()
            was_at_bottom = bool(view and float(view[1]) >= 0.995)
        except (tk.TclError, AttributeError, TypeError, ValueError, IndexError):
            pass

        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", content)
        widget.configure(state="disabled")
        try:
            if was_at_bottom:
                widget.see("end")
            elif previous_top is not None:
                widget.yview(previous_top)
        except (tk.TclError, AttributeError):
            pass

        if getattr(self, "current_page", None) == "logs" and not getattr(self, "closing", False):
            try:
                self._log_refresh_after_id = self.root.after(1500, self._refresh_log_page)
            except tk.TclError:
                self._log_refresh_after_id = None

    def _copy_content_to_clipboard(self, content: str, *, error_title: str = "Не удалось скопировать текст") -> str:
        if not content:
            return "break"
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(content)
            self.root.update_idletasks()
        except tk.TclError as exc:
            self.dialogs.showerror(error_title, str(exc), parent=self.root)
        return "break"

    def _copy_label_widget(self, widget) -> str:
        getter = getattr(widget, "_companion_text_getter", None)
        try:
            content = str(getter()) if callable(getter) else str(widget.cget("text") or "")
        except (tk.TclError, AttributeError, TypeError):
            content = ""
        return self._copy_content_to_clipboard(content)

    def _show_text_copy_menu(self, event, widget=None) -> str:
        self._copy_context_widget = widget or event.widget
        menu = getattr(self, "_copy_text_menu", None)
        if menu is None:
            p = self.palette or self._palette()
            menu = tk.Menu(
                self.root, tearoff=0, bg=p["panel_alt"], fg=p["text"],
                activebackground=p["accent"], activeforeground=p["button"],
                relief="flat", bd=0,
            )
            menu.add_command(label=self._t("Копировать текст"), command=self._copy_context_widget_text)
            self._copy_text_menu = menu
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _copy_context_widget_text(self) -> str:
        widget = getattr(self, "_copy_context_widget", None)
        if widget is None:
            return "break"
        return self._copy_label_widget(widget)

    def _copy_focused_text(self, _event=None):
        try:
            widget = self.root.focus_get()
        except (tk.TclError, AttributeError):
            widget = None
        if widget is None:
            return None
        if isinstance(widget, tk.Label):
            return self._copy_label_widget(widget)
        if isinstance(widget, tk.Canvas) and hasattr(widget, "_text"):
            return self._copy_content_to_clipboard(str(widget._text))
        if isinstance(widget, tk.Text):
            try:
                content = widget.get("sel.first", "sel.last")
            except tk.TclError:
                return None
            return self._copy_content_to_clipboard(content)
        text_entry_types = (tk.Entry, ttk.Entry, ttk.Combobox)
        if isinstance(widget, text_entry_types):
            try:
                if not widget.selection_present():
                    return None
                start = widget.index("sel.first")
                end = widget.index("sel.last")
                content = widget.get()[start:end]
            except (tk.TclError, AttributeError, TypeError, ValueError):
                return None
            return self._copy_content_to_clipboard(content)
        return None

    def _copy_log_text(self, selection_only: bool = False) -> str:
        widget = getattr(self, "log_text_widget", None)
        if widget is None or not widget.winfo_exists():
            return "break"
        try:
            if selection_only:
                try:
                    content = widget.get("sel.first", "sel.last")
                except tk.TclError:
                    return "break"
            else:
                content = widget.get("1.0", "end-1c")
        except tk.TclError:
            return "break"
        return self._copy_content_to_clipboard(content, error_title="Не удалось скопировать логи")

    def _copy_all_logs(self) -> str:
        return self._copy_log_text(selection_only=False)

    def _copy_selected_logs(self, _event=None) -> str:
        return self._copy_log_text(selection_only=True)

    def _select_all_logs(self, _event=None) -> str:
        widget = getattr(self, "log_text_widget", None)
        if widget is not None and widget.winfo_exists():
            try:
                widget.tag_add("sel", "1.0", "end-1c")
                widget.focus_set()
            except tk.TclError:
                pass
        return "break"

    def _show_log_context_menu(self, event) -> str:
        menu = getattr(self, "log_context_menu", None)
        if menu is not None:
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()
        return "break"

    def _open_log_folder(self) -> None:
        folder = launch_log_path().parent
        try:
            if IS_WINDOWS:
                os.startfile(str(folder))
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as exc:
            self.dialogs.showerror("Не удалось открыть папку логов", str(exc), parent=self.root)

    def _on_root_configure(self, event=None) -> None:
        """Debounce window resize events before recalculating the automatic UI scale."""
        if (self.closing or self._auto_scale_rebuilding
                or (event is not None and getattr(event, "widget", self.root) is not self.root)):
            return
        pending = self._auto_scale_after_id
        if pending is not None:
            try:
                self.root.after_cancel(pending)
            except tk.TclError:
                pass
        self._auto_scale_after_id = self.root.after(160, self._apply_auto_ui_scale)

    def _apply_auto_ui_scale(self) -> None:
        self._auto_scale_after_id = None
        if self.closing or self._auto_scale_rebuilding:
            return
        width = max(1, self.root.winfo_width())
        height = max(1, self.root.winfo_height())
        next_scale = calculate_auto_ui_scale(width, height)
        if abs(next_scale - self.ui_scale) < 0.02:
            return

        # Rebuild the widget tree only after the user stops resizing. Keep the
        # current page and scroll position so layout adaptation is not disruptive.
        previous_page = self.current_page
        previous_scroll = 0.0
        try:
            previous_scroll = float(self.content_canvas.yview()[0])
        except (tk.TclError, AttributeError, IndexError, TypeError, ValueError):
            pass
        self.ui_scale = next_scale
        self.current_page = previous_page
        self._save_settings()
        self._auto_scale_rebuilding = True
        try:
            self._build_ui()
        finally:
            self._auto_scale_rebuilding = False

        def restore_view() -> None:
            try:
                self.content_canvas.yview_moveto(previous_scroll)
            except tk.TclError:
                pass
        try:
            self.root.after_idle(restore_view)
        except tk.TclError:
            pass

    def _toggle_maximize(self) -> None:
        """Toggle the normal Windows maximize/restore state for the main window."""
        try:
            current_zoomed = str(self.root.state()) == "zoomed"
        except tk.TclError:
            try:
                current_zoomed = bool(self.root.attributes("-zoomed"))
            except tk.TclError:
                current_zoomed = False
        maximize = not current_zoomed
        try:
            self.root.state("zoomed" if maximize else "normal")
        except tk.TclError:
            # Some window managers expose maximize only as a wm attribute.
            try:
                self.root.attributes("-zoomed", maximize)
            except tk.TclError as exc:
                write_launch_log("Не удалось изменить размер окна Companion: " + str(exc))
                try:
                    self.cdp_status_var.set("Не удалось развернуть окно средствами оконного менеджера")
                except (AttributeError, tk.TclError):
                    pass

    def _on_content_wheel(self, event) -> None:
        if self.closing:
            return
        if getattr(event, "delta", 0):
            self.content_canvas.yview_scroll(int(-event.delta / 120), "units")

    def _prompt_external_tappo_restart(self) -> None:
        """Offer to relaunch an externally started Tappo using one elevated helper."""
        if (self.closing or self.tappo_started_by_companion or self.external_tappo_prompted
                or self.external_tappo_restart_pending):
            return
        self.external_tappo_prompted = True
        write_launch_log("Обнаружен Wuwa Tappo, запущенный не через Companion")
        should_restart = self.dialogs.askyesno(
            "Wuwa Tappo уже запущен",
            "Companion обнаружил Wuwa Tappo, который был запущен самостоятельно.\n\n"
            "В таком режиме Companion не может подключиться к балансу и таймерам.\n\n"
            "Перезапустить Wuwa Tappo через Companion?\n"
            "После подтверждения Windows запросит повышение прав UAC. Повышенный helper "
            "отправит штатный запрос закрытия всем окнам Tappo, дождётся завершения "
            "процесса и только затем запустит его заново. Принудительное завершение "
            "не используется.",
            parent=self.root,
            default=messagebox.NO,
        )
        if not should_restart:
            self.auto_farm_start_pending = False
            self.launch_feedback_active = True
            self.cdp_status_var.set(
                "Tappo оставлен запущенным самостоятельно · подключение Companion недоступно"
            )
            write_launch_log("Пользователь отказался перезапускать уже открытый Tappo")
            return

        process_ids = get_tappo_process_ids()
        if process_ids:
            write_launch_log(
                "Перезапуск внешнего Tappo через elevated helper; PID="
                + ",".join(str(pid) for pid in process_ids)
            )
            self.cdp_status_var.set("Ожидаю UAC · затем штатно закрою предыдущий Tappo и запущу его заново…")
            self.launch_feedback_active = True
            self.launch_tappo(close_existing_process_ids=process_ids)
        else:
            # The user may have closed Tappo while the confirmation dialog was open.
            write_launch_log("Tappo закрылся до подтверждения перезапуска; запускаю обычным способом")
            self.launch_tappo()

    # -------------------- Tappo state and native controls ------------------
    def _cdp_monitor_worker(self) -> None:
        """Poll Tappo and report initial connection, retries, loss, and recovery."""
        consecutive_failures = 0
        had_connection = False
        while not self.cdp_stop.is_set():
            try:
                if not self.tappo_running:
                    consecutive_failures = 0
                    had_connection = False
                    if not self.launch_feedback_active:
                        status = tappo_cdp.format_connection_status(
                            process_running=False, managed=False, connected=False
                        )
                        self._queue_cdp_update(None, None, status)
                elif self.launch_cdp_port is None:
                    consecutive_failures = 0
                    had_connection = False
                    if not self.launch_feedback_active:
                        status = tappo_cdp.format_connection_status(
                            process_running=True, managed=False, connected=False
                        )
                        self._queue_cdp_update(None, None, status)
                else:
                    port, state, error = tappo_cdp.find_tappo_state(self.launch_cdp_port, timeout=8.0)
                    if state is not None:
                        recovered = had_connection and consecutive_failures > 0
                        consecutive_failures = 0
                        had_connection = True
                        self._queue_cdp_update(
                            port, state, None,
                            "Связь восстановлена" if recovered else None,
                        )
                    else:
                        consecutive_failures += 1
                        status = tappo_cdp.format_connection_status(
                            process_running=True,
                            managed=True,
                            connected=False,
                            attempts=consecutive_failures,
                            error=error or "CDP не ответил",
                            recovered=had_connection,
                        )
                        self._queue_cdp_update(None, None, status)
            except Exception as exc:
                consecutive_failures += 1
                status = tappo_cdp.format_connection_status(
                    process_running=bool(self.tappo_running),
                    managed=self.launch_cdp_port is not None,
                    connected=False,
                    attempts=consecutive_failures,
                    error="Ошибка мониторинга: " + str(exc)[:120],
                    recovered=had_connection,
                )
                self._queue_cdp_update(None, None, status)
            self.cdp_stop.wait(CDP_POLL_MS / 1000.0)

    def _queue_cdp_update(self, port, state, error, notice=None) -> None:
        try:
            self.root.after(0, self._apply_cdp_update, port, state, error, notice)
        except tk.TclError:
            pass

    def _apply_cdp_update(self, port, state, error, notice=None) -> None:
        if self.closing:
            return
        if state is None:
            # A stale idle update may already be queued when the user presses Launch.
            if (self.launch_feedback_active and isinstance(error, str) and
                    (error.startswith("Tappo не запущен") or
                     error.startswith("Tappo запущен вне Companion"))):
                return
            self.cdp_state = None
            self.cdp_port = None
            self.cdp_logged_in = False
            if self.tappo_running and self.launch_cdp_port is None:
                self.profile_var.set("Запустите Tappo через Companion")
            elif self.tappo_running:
                self.profile_var.set("Ожидаю подключения к Tappo")
            else:
                self.profile_var.set("Войдите в WuwaTappo")
            self.balance_var.set("—")
            self.live_clicks_var.set("—")
            self.synced_clicks_var.set("Синхронизировано: — · Списано: —")
            # Keep local countdown deadlines alive when Tappo hides its chest UI
            # or the CDP connection briefly drops.
            self.lower_chest_var.set(self.chest_timers.format("lower"))
            self.upper_chest_var.set(self.chest_timers.format("upper"))
            self.cdp_status_var.set(error or "Нет соединения")
            if self.chest_timers.has_data("lower") or self.chest_timers.has_data("upper"):
                self.cdp_updated_var.set("Нет связи · таймеры продолжают локальный отсчёт")
            else:
                self.cdp_updated_var.set("Ожидание обнаружения сундуков в Tappo")
            self._refresh_tappo_launch_controls()
            return

        self.cdp_state = state
        self.launch_feedback_active = False
        self.cdp_port = int(port) if isinstance(port, int) else None
        self.cdp_logged_in = bool(state.get("logged_in"))
        if state.get("logged_in"):
            self.chest_timers.update(state)
        if not state.get("logged_in"):
            self.profile_var.set("Войдите в WuwaTappo")
            prefix = f"{notice} · " if notice else ""
            self.cdp_status_var.set(prefix + f"CDP подключён · порт {port} · требуется вход в Tappo")
            self.balance_var.set("Не выполнен вход")
        else:
            nickname = state.get("nickname")
            if isinstance(nickname, str) and nickname.strip():
                self.profile_var.set(" ".join(nickname.split())[:64])
            else:
                self.profile_var.set("Никнейм не найден")
            prefix = f"{notice} · " if notice else ""
            self.cdp_status_var.set(prefix + f"Подключено к оригинальному Tappo · локальный порт {port}")
            balance = state.get("balance")
            self.balance_var.set(self._format_number(balance) if isinstance(balance, int) else "Не определён")
        current = state.get("current_clicks")
        self.live_clicks_var.set(self._format_number(current) if isinstance(current, int) else "—")
        synced = state.get("synced_clicks")
        consumed = state.get("consumed_clicks")
        self.synced_clicks_var.set(
            f"Синхронизировано: {self._format_number(synced)} · Списано: {self._format_number(consumed)}"
        )
        if state.get("logged_in"):
            self.lower_chest_var.set(self.chest_timers.format("lower"))
            self.upper_chest_var.set(self.chest_timers.format("upper"))
        else:
            self.lower_chest_var.set(self.chest_timers.format("lower", "Войди в Tappo"))
            self.upper_chest_var.set(self.chest_timers.format("upper", "Войди в Tappo"))
        self.cdp_updated_var.set("Обновлено только что · источник: интерфейс оригинального Tappo")
        self._refresh_tappo_launch_controls()
        if state.get("logged_in") and self.auto_farm_start_pending and not self.auto_farm_start_scheduled:
            self.auto_farm_start_scheduled = True
            self.root.after(700, self._run_pending_auto_farm_start)

    def _restart_companion(self) -> None:
        """Restart Companion now, applying a verified pending update when available."""
        if self.closing:
            return
        if self._update_install_started:
            self.update_check_status_var.set("Установщик уже запущен · Companion закроется после проверки готовности")
            return
        if self._manual_update_check_busy or self._update_download_busy:
            self.update_check_status_var.set("Сначала дождись завершения проверки или загрузки обновления")
            return
        if self.launch_pending or self.external_tappo_restart_pending:
            self.update_check_status_var.set("Дождись завершения запуска или перезапуска Wuwa Tappo")
            return

        active = bool(self.running)
        prompt = (
            "Сейчас работает автофарм. Перезапустить Companion и остановить текущую операцию?"
            if active else
            "Перезапустить Companion сейчас? Открытый Wuwa Tappo останется запущенным."
        )
        if not self.dialogs.askyesno(
            "Перезагрузка Companion",
            self._t(prompt),
            parent=self.root,
            default=messagebox.NO,
        ):
            return

        if active:
            self.stop(show_message=False)

        # A manual restart is an explicit choice to install an already downloaded
        # and checksum-verified update, even when automatic installation is off.
        if (
            self._pending_update_release is not None
            and self._pending_exe_update is not None
            and self._pending_exe_update.is_file()
            and getattr(sys, "frozen", False)
        ):
            self._try_install_pending_exe_update(force_manual=True)
            return
        if (
            self._pending_update_release is not None
            and self._pending_update_archive is not None
            and self._pending_update_archive.is_file()
            and not getattr(sys, "frozen", False)
        ):
            self._try_install_pending_update(force_manual=True)
            return

        self._start_companion_process_restart()

    def _start_companion_process_restart(self) -> None:
        """Start a small helper that relaunches this exact install after this PID exits."""
        helper = app_resource_path("scripts/restart_companion.ps1")
        if not helper.is_file():
            message = "В комплекте приложения отсутствует scripts/restart_companion.ps1"
            self.update_check_status_var.set(message)
            self.dialogs.showerror("Не удалось перезапустить Companion", message, parent=self.root)
            write_launch_log(message)
            return

        executable = Path(sys.executable).resolve()
        working_directory = (
            executable.parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parent
        )
        restart_arguments = (
            list(sys.argv[1:]) if getattr(sys, "frozen", False)
            else [str(Path(__file__).resolve()), *sys.argv[1:]]
        )
        argument_line = subprocess.list2cmdline(restart_arguments)
        helper_dir = Path(tempfile.mkdtemp(prefix="WuwaTappoCompanion_Restart_"))
        ready_path = helper_dir / "restart.ready"
        log_path = settings_path().parent / "restart-companion.log"
        arguments = [
            "powershell.exe", "-NoProfile", "-NonInteractive",
            "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
            "-File", str(helper),
            "-ParentProcessId", str(os.getpid()),
            "-ExecutablePath", str(executable),
            "-WorkingDirectory", str(working_directory),
            "-ArgumentLine", argument_line,
            "-ReadyPath", str(ready_path),
            "-LogPath", str(log_path),
        ]
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        process = None
        try:
            self._save_settings()
            process = subprocess.Popen(
                arguments,
                cwd=str(working_directory),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creation_flags,
            )
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not ready_path.is_file():
                exit_code = process.poll()
                if exit_code is not None:
                    raise RuntimeError(
                        f"PowerShell-helper завершился до подтверждения запуска (код {exit_code})"
                    )
                time.sleep(0.05)
            if not ready_path.is_file():
                raise RuntimeError("PowerShell-helper не подтвердил готовность за 3 секунды")
            self.update_check_status_var.set("Перезапускаю Companion…")
            write_launch_log(
                "Пользователь подтвердил перезапуск Companion; helper дождётся завершения "
                f"текущего PID={os.getpid()} и запустит {executable}"
            )
            self.close()
        except Exception as exc:
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=2.0)
                except Exception:
                    pass
            message = f"Не удалось подготовить перезапуск Companion: {str(exc)[:160]}"
            self.update_check_status_var.set(message)
            write_launch_log(message)
            self.dialogs.showerror("Не удалось перезапустить Companion", message, parent=self.root)

    def _manual_update_check(self) -> None:
        """Run an explicit user-requested GitHub check and show its result in Settings."""
        if self.closing or self._manual_update_check_busy:
            return
        self._manual_update_check_busy = True
        self.update_check_status_var.set("Проверяю GitHub…")
        if self.manual_update_button is not None:
            self.manual_update_button.configure(state="disabled", text="Проверка…")
        threading.Thread(target=self._manual_update_check_worker,
                         name="GitHubManualUpdateCheck", daemon=True).start()

    def _manual_update_check_worker(self) -> None:
        try:
            latest = fetch_latest_release(
                GITHUB_REPOSITORY, timeout=UPDATE_CHECK_TIMEOUT_SECONDS
            )
        except Exception as exc:
            message = str(exc)
            try:
                self.root.after(0, self._finish_manual_update_error, message)
            except (tk.TclError, RuntimeError):
                pass
            return
        try:
            self.root.after(0, self._finish_manual_update_success, latest)
        except (tk.TclError, RuntimeError):
            pass

    def _finish_manual_update_error(self, message: str) -> None:
        if self.closing:
            return
        self._manual_update_check_busy = False
        if self.manual_update_button is not None:
            self.manual_update_button.configure(state="normal", text="Проверить обновления")
        self.update_check_status_var.set(message)
        write_launch_log("Manual GitHub update check failed; details are shown in the Companion UI")

    def _finish_manual_update_success(self, latest: LatestRelease) -> None:
        if self.closing:
            return
        self._manual_update_check_busy = False
        if self.manual_update_button is not None:
            self.manual_update_button.configure(state="normal", text="Проверить обновления")
        try:
            newer = is_newer_version(latest.version, VERSION)
        except ValueError as exc:
            self.update_check_status_var.set(f"Некорректная версия релиза: {exc}")
            return
        if newer:
            self.update_check_status_var.set(f"Доступна версия {latest.version}")
            self._handle_new_release(latest, user_requested=True)
        else:
            self.update_check_status_var.set(f"Обновлений нет · последняя {latest.version}")
            write_launch_log(f"Manual GitHub update check: v{VERSION} is up to date")

    def _start_update_check(self) -> None:
        """Start one non-blocking check for a newer stable GitHub release."""
        if self.closing or self._update_check_started:
            return
        self._update_check_started = True
        self._update_check_thread = threading.Thread(
            target=self._update_check_worker,
            name="GitHubUpdateCheck",
            daemon=True,
        )
        self._update_check_thread.start()

    def _update_check_worker(self) -> None:
        """Run the network request away from Tk's UI thread."""
        try:
            release = check_for_update(
                VERSION,
                GITHUB_REPOSITORY,
                timeout=UPDATE_CHECK_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            # Update checking is best-effort. Offline mode, rate limits, DNS,
            # and GitHub downtime must not prevent normal Companion startup.
            write_launch_log(f"GitHub automatic update check failed: {type(exc).__name__}")
            return
        if release is None:
            write_launch_log(f"GitHub automatic update check: v{VERSION} is up to date")
            return
        try:
            self.root.after(0, self._handle_new_release, release)
        except (tk.TclError, RuntimeError):
            # The user may close the window while the request is in flight.
            return

    def _handle_new_release(self, release: LatestRelease, *, user_requested: bool = False) -> None:
        """Handle a stable release without interrupting startup or silently replacing the app."""
        if self.closing:
            return
        self._pending_update_release = release
        write_launch_log(
            f"New Companion release found: v{release.version} (installed v{VERSION})"
        )
        if getattr(sys, "frozen", False):
            if self.auto_install_updates_var.get():
                self._download_exe_update(release)
            elif user_requested:
                self._show_update_offer(release)
            else:
                self.update_check_status_var.set(
                    f"Доступна версия {release.version} · автоматическая установка выключена"
                )
            return
        if self.auto_install_updates_var.get():
            self._download_update_release(release)
        elif user_requested:
            self._show_update_offer(release)
        else:
            self.update_check_status_var.set(
                f"Доступна версия {release.version} · автоустановка выключена"
            )
            write_launch_log("Automatic updates are disabled; Companion remains open")

    def _on_auto_update_setting_change(self) -> None:
        self._save_settings()
        if self.auto_install_updates_var.get():
            if getattr(sys, "frozen", False):
                if self._pending_exe_update is not None and self._pending_exe_update_sha256:
                    self._try_install_pending_exe_update()
                elif self._pending_update_release is not None:
                    self._download_exe_update(self._pending_update_release)
            elif self._pending_update_archive is not None:
                self._try_install_pending_update()
            elif self._pending_update_release is not None:
                self._download_update_release(self._pending_update_release)
            else:
                self.update_check_status_var.set("Автоустановка включена · будет установлено только проверенное стабильное обновление")
        else:
            self.update_check_status_var.set("Автоустановка обновлений выключена · Companion не будет закрываться для установки")
            write_launch_log("Automatic update installation disabled by user")

    def _remember_tappo_for_update_restart(self) -> None:
        """Persist whether Tappo needs reconnecting after Companion restarts."""
        was_running = bool(self.tappo_running or is_tappo_running())
        self._restart_tappo_after_update_pending = was_running
        if was_running:
            write_launch_log(
                "Wuwa Tappo was running before the update; the new Companion will restore it via the elevated helper"
            )

    def _download_exe_update(self, release: LatestRelease) -> None:
        """Download and verify the EXE build for frozen installations."""
        if self.closing or self._update_download_busy or self._update_install_started:
            return
        if not IS_WINDOWS or not release.exe_url or not release.exe_checksum_url:
            self.update_check_status_var.set("В релизе нет проверенной Windows EXE-сборки")
            write_launch_log(f"Release v{release.version} is missing the Windows EXE or SHA-256 asset")
            return

        destination = settings_path().parent / "updates" / (
            f"WuwaTappo_Companion_v{release.version}_Windows_x64.exe"
        )
        if (
            self._pending_exe_update is not None
            and self._pending_exe_update_sha256 is not None
            and re.fullmatch(r"[0-9a-f]{64}", self._pending_exe_update_sha256.lower())
            and self._pending_exe_update.is_file()
            and self._pending_exe_update.resolve() == destination.resolve()
        ):
            self._pending_update_release = release
            self._try_install_pending_exe_update()
            return

        self._pending_exe_update = None
        self._pending_exe_update_sha256 = None
        self._pending_update_release = release

        # A file left in AppData may be stale or modified. Always fetch it again
        # and verify it against the release's published checksum before use.
        self._update_download_busy = True
        self.update_check_status_var.set(f"Скачиваю полную EXE-сборку v{release.version} с GitHub…")
        threading.Thread(
            target=self._download_exe_update_worker,
            args=(release, destination),
            name="GitHubExeUpdateDownload",
            daemon=True,
        ).start()

    def _download_exe_update_worker(self, release: LatestRelease, destination: Path) -> None:
        try:
            executable, expected_sha256 = download_exe_update_verified(
                release, destination, timeout=120.0
            )
        except Exception as exc:
            message = str(exc)
            try:
                self.root.after(0, self._finish_exe_update_download_error, release, message)
            except (tk.TclError, RuntimeError):
                pass
            return
        try:
            self.root.after(0, self._finish_exe_update_download, release, executable, expected_sha256)
        except (tk.TclError, RuntimeError):
            return

    def _finish_exe_update_download_error(self, release: LatestRelease, message: str) -> None:
        if self.closing:
            return
        self._update_download_busy = False
        self.update_check_status_var.set(f"Не удалось скачать EXE v{release.version}: {message[:110]}")
        write_launch_log(f"Failed to download EXE v{release.version}; details are shown in the Companion UI")

    def _finish_exe_update_download(
        self, release: LatestRelease, executable: Path, expected_sha256: str
    ) -> None:
        if self.closing:
            return
        self._update_download_busy = False
        self._pending_update_release = release
        self._pending_exe_update = executable
        self._pending_exe_update_sha256 = expected_sha256
        self.update_check_status_var.set(
            f"Полная сборка v{release.version} скачана · подготовка перезапуска Companion"
        )
        write_launch_log(
            f"Downloaded and SHA-256-verified EXE v{release.version}: {executable}"
        )
        self._try_install_pending_exe_update()

    def _try_install_pending_exe_update(self, *, force_manual: bool = False) -> None:
        """Install the verified EXE after the user-triggered Companion restart."""
        if (
            self.closing
            or self._update_install_started
            or (not self.auto_install_updates_var.get() and not force_manual)
            or self._pending_update_release is None
            or self._pending_exe_update is None
            or not self._pending_exe_update.is_file()
            or not re.fullmatch(
                r"[0-9a-f]{64}", str(self._pending_exe_update_sha256 or "").lower()
            )
            or not getattr(sys, "frozen", False)
        ):
            return
        if self.running or self.launch_pending or self.external_tappo_restart_pending:
            self.update_check_status_var.set(
                f"EXE v{self._pending_update_release.version} скачан · "
                "установка после завершения текущей операции"
            )
            return
        if not IS_WINDOWS:
            self.update_check_status_var.set("Автоустановка EXE доступна только в Windows 10/11")
            return

        release = self._pending_update_release
        executable = self._pending_exe_update
        if should_block_automatic_exe_update(release.version, force_manual=force_manual):
            self.update_check_status_var.set(
                f"Автоустановка v{release.version} приостановлена после отката. "
                "Для повторной попытки используй «Перезапустить Companion»."
            )
            write_launch_log(
                f"Automatic EXE installation of v{release.version} skipped after a previous rollback; manual retry remains available"
            )
            return
        target_exe = Path(sys.executable).resolve()
        helper_directory = settings_path().parent / "updates" / "helpers"
        helper_path = None
        ready_path = None
        installer_process = None
        try:
            helper_path = prepare_exe_update_helper_copy(helper_directory)
            ready_path = Path(str(helper_path) + ".ready")
            arguments = build_exe_update_helper_arguments(
                helper_path,
                target_exe,
                executable,
                os.getpid(),
                release.version,
                launch_log_path(),
                ready_path,
                self._pending_exe_update_sha256,
            )
            self._remember_tappo_for_update_restart()
            self._save_settings()

            installer_process = subprocess.Popen(
                arguments,
                cwd=str(target_exe.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            )

            self._update_install_started = True
            self._update_installer_process = installer_process
            self._update_installer_helper_path = helper_path
            self._update_installer_ready_path = ready_path
            self._update_installer_started_at = time.monotonic()
            self.update_check_status_var.set(
                f"Подготовлено обновление EXE v{release.version} · перезапускаю Companion"
            )
            write_launch_log(
                f"Started temporary Companion EXE updater for v{release.version}; waiting for ready marker"
            )
            self.root.after(150, self._poll_update_installer_start)
        except Exception as exc:
            if installer_process is not None:
                try:
                    stop_companion_process_tree(installer_process, timeout=10.0)
                except Exception:
                    pass
            if helper_path is not None:
                schedule_exe_update_helper_cleanup(helper_path)
            if ready_path is not None:
                try:
                    ready_path.unlink()
                except OSError:
                    pass
            self._update_install_started = False
            self._update_installer_process = None
            self._update_installer_helper_path = None
            self._update_installer_ready_path = None
            self._update_installer_started_at = None
            self._restart_tappo_after_update_pending = False
            self._save_settings()
            self.update_check_status_var.set(f"Не удалось начать установку EXE: {str(exc)[:110]}")
            write_launch_log(f"Could not start EXE update helper for v{release.version}: {exc}")

    def _download_update_release(self, release: LatestRelease) -> None:
        if self.closing or self._update_download_busy or self._update_install_started:
            return
        if not IS_WINDOWS:
            self.update_check_status_var.set("Автоустановка доступна только в Windows 10/11")
            return
        destination = settings_path().parent / "updates" / (
            f"WuwaTappo_Companion_v{release.version}_Update.zip"
        )
        if (
            self._pending_update_archive is not None
            and self._pending_update_archive_sha256 is not None
            and re.fullmatch(r"[0-9a-f]{64}", self._pending_update_archive_sha256.lower())
            and self._pending_update_archive.is_file()
            and self._pending_update_archive.resolve() == destination.resolve()
        ):
            self._pending_update_release = release
            if self.auto_install_updates_var.get():
                self._try_install_pending_update()
            return

        self._pending_update_archive = None
        self._pending_update_archive_sha256 = None
        self._pending_update_release = release
        self._update_download_busy = True
        self.update_check_status_var.set(f"Скачиваю обновление v{release.version} с GitHub…")
        threading.Thread(
            target=self._download_update_worker,
            args=(release, destination),
            name="GitHubUpdateDownload",
            daemon=True,
        ).start()

    def _download_update_worker(self, release: LatestRelease, destination: Path) -> None:
        try:
            archive, expected_sha256 = download_update_archive_verified(
                release, destination, timeout=UPDATE_DOWNLOAD_TIMEOUT_SECONDS
            )
        except Exception as exc:
            message = str(exc)
            try:
                self.root.after(0, self._finish_update_download_error, release, message)
            except (tk.TclError, RuntimeError):
                pass
            return
        try:
            self.root.after(0, self._finish_update_download, release, archive, expected_sha256)
        except (tk.TclError, RuntimeError):
            return

    def _finish_update_download_error(self, release: LatestRelease, message: str) -> None:
        if self.closing:
            return
        self._update_download_busy = False
        self.update_check_status_var.set(f"Не удалось скачать v{release.version}: {message[:110]}")
        write_launch_log(f"Failed to download Update ZIP v{release.version}; details are shown in the Companion UI")

    def _finish_update_download(
        self, release: LatestRelease, archive: Path, expected_sha256: str
    ) -> None:
        if self.closing:
            return
        self._update_download_busy = False
        self._pending_update_release = release
        self._pending_update_archive = archive
        self._pending_update_archive_sha256 = expected_sha256
        self.update_check_status_var.set(
            f"Обновление v{release.version} скачано · подготовка перезапуска Companion"
        )
        write_launch_log(
            f"Downloaded and SHA-256-verified Update ZIP v{release.version}: {archive}"
        )
        self._try_install_pending_update()

    def _try_install_pending_update(self, *, force_manual: bool = False) -> None:
        """Install only after both Companion automation and the original Tappo are idle."""
        if (
            self.closing
            or self._update_install_started
            or (not self.auto_install_updates_var.get() and not force_manual)
            or self._pending_update_release is None
            or self._pending_update_archive is None
            or not self._pending_update_archive.is_file()
            or not re.fullmatch(
                r"[0-9a-f]{64}", str(self._pending_update_archive_sha256 or "").lower()
            )
        ):
            return
        if getattr(sys, "frozen", False):
            self.update_check_status_var.set(
                "Автоустановка Update.zip отключена для EXE-сборки · требуется полный EXE-релиз"
            )
            write_launch_log("Update ZIP installation skipped: frozen EXE builds require a full EXE release")
            return
        if self.running or self.launch_pending or self.external_tappo_restart_pending:
            self.update_check_status_var.set(
                f"Обновление v{self._pending_update_release.version} скачано · "
                "установка после завершения текущей операции"
            )
            return
        if not IS_WINDOWS:
            self.update_check_status_var.set("Автоустановка доступна только в Windows 10/11")
            return

        release = self._pending_update_release
        archive = self._pending_update_archive
        install_root = Path(__file__).resolve().parent
        bootstrap_dir = None
        helper_path = None
        installer_process = None
        try:
            archive_bytes = read_verified_update_archive(
                archive, self._pending_update_archive_sha256
            )
            with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as package:
                helper_bytes = package.read("scripts/auto_update.ps1")
            bootstrap_dir = Path(tempfile.mkdtemp(prefix="WuwaTappoCompanion_Updater_"))
            helper_path = bootstrap_dir / "auto_update.ps1"
            helper_path.write_bytes(helper_bytes)
            backup_root = settings_path().parent / "update-backups"
            log_path = launch_log_path()
            ready_path = bootstrap_dir / "updater.ready"
            arguments = [
                powershell_executable(),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-WindowStyle",
                "Hidden",
                "-File",
                str(helper_path),
                "-InstallRoot",
                str(install_root),
                "-ArchivePath",
                str(archive),
                "-ExpectedSha256",
                self._pending_update_archive_sha256,
                "-ParentProcessId",
                str(os.getpid()),
                "-ExpectedVersion",
                release.version,
                "-RestartPython",
                sys.executable,
                "-RestartScript",
                str(Path(__file__).resolve()),
                "-BackupRoot",
                str(backup_root),
                "-LogPath",
                str(log_path),
                "-ReadyPath",
                str(ready_path),
            ]
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0
            )
            self._remember_tappo_for_update_restart()
            self._save_settings()
            installer_process = subprocess.Popen(
                arguments,
                cwd=str(install_root),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creation_flags,
            )
            self._update_install_started = True
            self._update_installer_process = installer_process
            self._update_installer_helper_path = helper_path
            self._update_installer_ready_path = ready_path
            self._update_installer_started_at = time.monotonic()
            self.update_check_status_var.set(
                f"Подтверждаю запуск установщика v{release.version} · Companion пока не закрывается"
            )
            write_launch_log(
                f"Started source update helper for v{release.version}; log={log_path}"
            )
            self.root.after(150, self._poll_update_installer_start)
        except Exception as exc:
            process_stopped = installer_process is None
            if installer_process is not None:
                try:
                    process_stopped = stop_companion_process_tree(installer_process, timeout=10.0)
                except Exception:
                    process_stopped = installer_process.poll() is not None
            if bootstrap_dir is not None and process_stopped:
                shutil.rmtree(bootstrap_dir, ignore_errors=True)
            self._update_install_started = False
            self._update_installer_process = None
            self._update_installer_helper_path = None
            self._update_installer_ready_path = None
            self._update_installer_started_at = None
            self._pending_update_release = None
            self._pending_update_archive = None
            self._pending_update_archive_sha256 = None
            self._restart_tappo_after_update_pending = False
            self._save_settings()
            self.update_check_status_var.set(f"Не удалось начать установку: {str(exc)[:110]}")
            write_launch_log(f"Could not start source update helper for v{release.version}: {exc}")

    def _fail_update_installer_start(self, message: str) -> None:
        """Keep Companion open and stop the complete helper process tree on failure."""
        process = self._update_installer_process
        helper_path = self._update_installer_helper_path
        ready_path = self._update_installer_ready_path
        process_stopped = process is None
        if process is not None:
            try:
                process_stopped = stop_companion_process_tree(process, timeout=10.0)
            except Exception:
                process_stopped = process.poll() is not None
        self._update_install_started = False
        self._update_installer_process = None
        self._update_installer_helper_path = None
        self._update_installer_ready_path = None
        self._update_installer_started_at = None
        self._update_installer_ready_check_scheduled = False
        self._restart_tappo_after_update_pending = False
        if helper_path is not None and process_stopped:
            if helper_path.suffix.casefold() == ".ps1":
                shutil.rmtree(helper_path.parent, ignore_errors=True)
            else:
                schedule_exe_update_helper_cleanup(helper_path)
        if ready_path is not None:
            try:
                ready_path.unlink()
            except OSError:
                pass
        self._save_settings()
        self.update_check_status_var.set(message)
        write_launch_log("Update helper did not start; Companion was kept open")
        self.dialogs.showerror(
            "Не удалось запустить установщик обновления",
            message + "\n\nЖурнал: " + str(launch_log_path()),
            parent=self.root,
        )

    def _confirm_update_installer_ready(
        self,
        process: subprocess.Popen,
        ready_path: Path,
    ) -> None:
        """Recheck that the helper is alive after signalling readiness, before closing the UI."""
        if self.closing or self._update_installer_process is not process:
            return

        self._update_installer_ready_check_scheduled = False
        exit_code = process.poll()
        if exit_code is not None:
            self._fail_update_installer_start(
                f"Установщик завершился после подготовки обновления (код {exit_code}). Companion оставлен открытым."
            )
            return
        if not Path(ready_path).is_file():
            self._fail_update_installer_start(
                "Установщик потерял маркер готовности до закрытия Companion. Companion оставлен открытым."
            )
            return

        write_launch_log(
            "Update installer stayed alive after the ready handshake; closing Companion for file replacement"
        )
        self._update_installer_process = None
        self._update_installer_helper_path = None
        self._update_installer_ready_path = None
        self._update_installer_started_at = None
        self.root.after(250, self.close)

    def _poll_update_installer_start(self) -> None:
        """Close Companion only after the update helper has staged the download."""
        if self.closing:
            return
        process = self._update_installer_process
        ready_path = self._update_installer_ready_path
        started_at = self._update_installer_started_at
        if process is None or ready_path is None or started_at is None:
            return

        exit_code = process.poll()
        if exit_code is not None:
            self._fail_update_installer_start(
                f"Установщик завершился до подготовки обновления (код {exit_code}). Companion оставлен открытым."
            )
            return

        if ready_path.is_file():
            if not self._update_installer_ready_check_scheduled:
                self._update_installer_ready_check_scheduled = True
                self.root.after(
                    500,
                    self._confirm_update_installer_ready,
                    process,
                    ready_path,
                )
            return

        if time.monotonic() - started_at >= 30.0:
            self._fail_update_installer_start(
                "Установщик не подготовился за 30 секунд. Companion оставлен открытым, EXE не заменён."
            )
            return

        self.root.after(150, self._poll_update_installer_start)

    def _show_update_offer(self, release: LatestRelease) -> None:
        """Offer the GitHub release page when automatic installation is disabled."""
        if self.closing:
            return
        write_launch_log(
            f"New Companion release found: v{release.version} (installed v{VERSION})"
        )
        accepted = self.dialogs.askyesno(
            "Доступно обновление Wuwa Tappo Companion",
            f"Установлена версия: {VERSION}\n"
            f"Доступна новая версия: {release.version}\n\n"
            "Открыть страницу обновления на GitHub?\n"
            "Скачивание и установка будут выполняться вручную.",
            parent=self.root,
        )
        if not accepted:
            return
        try:
            opened = webbrowser.open(release.url, new=2, autoraise=True)
        except Exception:
            opened = False
        if not opened:
            self.dialogs.showinfo(
                "Страница обновления",
                "Не удалось автоматически открыть браузер.\n"
                f"Открой эту страницу вручную:\n{release.url}",
                parent=self.root,
            )

    def _run_pending_auto_farm_start(self) -> None:
        self.auto_farm_start_scheduled = False
        if self.auto_farm_start_pending:
            self._complete_auto_farm_start()

    @staticmethod
    def _format_number(value) -> str:
        if not isinstance(value, int) or isinstance(value, bool):
            return "—"
        return f"{value:,}".replace(",", " ")

    def _stale_legacy_cdp_entries(self, entries=None) -> list[dict]:
        """Return old CDP values, excluding the temporary value used by this live launch."""
        if entries is None:
            entries = tappo_cdp.find_legacy_cdp_entries()
        active_value = f"--remote-debugging-port={self.launch_cdp_port}" if self.launch_cdp_port else None
        return [
            entry for entry in entries
            if not (entry.get("hive") == "HKLM" and entry.get("value") == active_value)
        ]

    def _refresh_tappo_launch_controls(self) -> None:
        if self.launch_tappo_button is None:
            return
        legacy_entries = self._stale_legacy_cdp_entries()
        if self.legacy_cleanup_button is not None:
            if legacy_entries:
                self.legacy_cleanup_button.pack(side="left", padx=(7, 0))
            else:
                self.legacy_cleanup_button.pack_forget()
        settings_cleanup_button = getattr(self, "legacy_cleanup_button_settings", None)
        if settings_cleanup_button is not None:
            if legacy_entries:
                settings_cleanup_button.pack(anchor="w")
            else:
                settings_cleanup_button.pack_forget()
        if self.cdp_state is not None:
            self.launch_tappo_button.configure(text="Wuwa Tappo запущен через Companion", state="disabled")
        elif self.tappo_running and self.launch_cdp_port is None:
            self.launch_tappo_button.configure(text="Закрой Tappo и запусти здесь", state="disabled")
        elif self.tappo_running:
            self.launch_tappo_button.configure(text="Ожидаю подключения Tappo…", state="disabled")
        elif self.launch_pending or self.launch_started_at is not None:
            self.launch_tappo_button.configure(text="Запуск уже выполняется…", state="disabled")
        else:
            self.launch_tappo_button.configure(text="Запустить Wuwa Tappo", state="normal")

    def cleanup_legacy_cdp_setup(self) -> None:
        """Remove only orphaned legacy CDP values while Tappo is fully closed."""
        if getattr(self, "launch_pending", False) or getattr(self, "launch_cdp_port", None) is not None or is_tappo_running():
            self.dialogs.showwarning(
                "Очистка пока недоступна",
                "Сейчас Wuwa Tappo запущен или его запуск ещё проверяется.\n\n"
                "Очистка CDP-записи во время работы Tappo может оборвать подключение. "
                "Сначала полностью закрой Wuwa Tappo и дождись завершения запуска в Companion.",
                parent=self.root,
            )
            return
        detected_entries = tappo_cdp.find_legacy_cdp_entries()
        entries = self._stale_legacy_cdp_entries(detected_entries)
        if not entries:
            if detected_entries:
                title = "Активная настройка сохранена"
                details = (
                    "Найдена только временная CDP-запись текущего запуска Wuwa Tappo. "
                    "Она нужна работающему Companion и не будет удалена вручную. "
                    "Helper удалит её автоматически после закрытия Tappo."
                )
            else:
                title = "Зависшие настройки не найдены"
                details = (
                    "В HKLM и HKCU не найдены старые записи WuwaTappo.exe с параметром "
                    "--remote-debugging-port. Ничего удалять не требуется."
                )
            self.dialogs.showinfo(title, details, parent=self.root)
            self._refresh_tappo_launch_controls()
            return

        lines = [f"{entry['hive']}: {entry['value']}" for entry in entries]
        details = "\n".join(lines)
        accepted = self.dialogs.askyesno(
            "Проверка старой настройки",
            "Найдены следующие параметры WebView2 для WuwaTappo.exe, совпадающие с точным форматом старой настройки Companion:\n\n"
            + details
            + "\n\nБудут удалены только перечисленные значения WuwaTappo.exe. Остальные значения и разделы реестра останутся нетронутыми. Для HKLM Windows запросит подтверждение UAC. Продолжить?",
            parent=self.root,
        )
        if not accepted:
            return

        removed = []
        errors = []
        for entry in entries:
            if entry["hive"] == "HKCU":
                try:
                    import winreg
                    with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER,
                        tappo_cdp.LEGACY_CDP_REGISTRY_PATH,
                        0,
                        winreg.KEY_SET_VALUE | getattr(winreg, "KEY_WOW64_64KEY", 0),
                    ) as key:
                        current, _kind = winreg.QueryValueEx(key, tappo_cdp.LEGACY_CDP_VALUE_NAME)
                        if current != entry["value"]:
                            raise RuntimeError("Значение изменилось после проверки; удаление отменено.")
                        winreg.DeleteValue(key, tappo_cdp.LEGACY_CDP_VALUE_NAME)
                    removed.append("HKCU")
                except Exception as exc:
                    errors.append(f"HKCU: {exc}")
            elif entry["hive"] == "HKLM":
                script = app_resource_path("Cleanup_Legacy_CDP.ps1")
                if not script.is_file():
                    errors.append("Не найден Cleanup_Legacy_CDP.ps1 в комплекте приложения.")
                    continue
                params = build_powershell_file_arguments(
                    script, {"Hive": "HKLM", "ExpectedValue": entry["value"]}
                )
                try:
                    shell_execute_elevated(powershell_executable(), params, str(script.parent))
                    removed.append("HKLM (запущена проверяемая очистка с UAC)")
                except Exception as exc:
                    errors.append(f"HKLM: {exc}")

        summary = "\n".join(removed + errors) or "Нет изменений."
        self.dialogs.showinfo(
            "Результат проверки",
            summary + "\n\nОчистка разрешена только при полностью закрытом Tappo. Если Windows запросила UAC, дождись результата отдельного окна очистки; после этого можно снова запускать Tappo через Companion.",
            parent=self.root,
        )
        self.root.after(1500, self._refresh_tappo_launch_controls)

    def choose_tappo_executable(self, show_confirmation: bool = True) -> bool:
        initial_dir = None
        if self.tappo_exe_path:
            saved_path = Path(self.tappo_exe_path)
            if saved_path.is_file():
                initial_dir = str(saved_path.parent)
        selected = filedialog.askopenfilename(
            parent=self.root,
            title="Выбери WuwaTappo.exe",
            initialdir=initial_dir,
            filetypes=[("Wuwa Tappo", "WuwaTappo.exe"), ("Исполняемые файлы", "*.exe")],
        )
        if not selected:
            return False
        path = Path(selected).expanduser().resolve()
        if not path.is_file() or path.name.casefold() not in TAPPO_EXE_NAMES:
            self.dialogs.showerror(
                "Неподходящий файл",
                "Выбери именно WuwaTappo.exe из папки установленного Wuwa Tappo.",
                parent=self.root,
            )
            return False
        self.tappo_exe_path = str(path)
        if hasattr(self, "tappo_path_label"):
            try:
                self.tappo_path_label.configure(text=self.tappo_exe_path)
            except tk.TclError:
                pass
        self._save_settings()
        if show_confirmation:
            self.dialogs.showinfo(
                "Путь сохранён",
                "Путь к Wuwa Tappo сохранён. Теперь запускай его кнопкой «Запустить Wuwa Tappo» в Companion.",
                parent=self.root,
            )
        return True

    def launch_tappo(self, close_existing_process_ids: Optional[list[int]] = None) -> None:
        """Run the launcher, optionally asking its elevated helper to close an external Tappo first."""
        write_launch_log("Кнопка запуска Companion нажата")
        self.launch_feedback_active = True
        self.cdp_status_var.set("Подготавливаю запуск Wuwa Tappo…")
        try:
            self.root.update_idletasks()
        except tk.TclError:
            pass
        try:
            self._launch_tappo_impl(close_existing_process_ids=close_existing_process_ids)
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            write_launch_log("Необработанная ошибка запуска: " + detail)
            self.cdp_status_var.set("Ошибка обработчика запуска · " + detail[:110])
            try:
                self.root.update_idletasks()
                self.dialogs.showerror(
                    "Ошибка запуска Wuwa Tappo",
                    detail + "\n\nДиагностика сохранена в:" + "\n" + str(launch_log_path()),
                    parent=self.root,
                )
            except Exception:
                pass

    def _launch_tappo_impl(self, close_existing_process_ids: Optional[list[int]] = None) -> None:
        """Launch Tappo elevated; the helper may gracefully close previously running PIDs."""
        if getattr(self, "external_tappo_restart_pending", False):
            self.cdp_status_var.set("Ожидаю закрытия уже запущенного Wuwa Tappo…")
            self._refresh_tappo_launch_controls()
            return
        if self.launch_pending or self.launch_started_at is not None:
            write_launch_log("Повторное нажатие проигнорировано: запуск Tappo уже выполняется")
            self.cdp_status_var.set("Запуск Wuwa Tappo уже выполняется · повторный запуск не нужен")
            self._refresh_tappo_launch_controls()
            return
        if not IS_WINDOWS:
            self.cdp_status_var.set("Запуск Tappo доступен только в Windows")
            self.dialogs.showerror("Недоступно", "Запуск Wuwa Tappo через Companion поддерживается только в Windows.", parent=self.root)
            return
        write_launch_log("Проверка: Windows; проверяю, не запущен ли Tappo")
        if is_tappo_running() and not close_existing_process_ids:
            if self.launch_cdp_port is not None:
                self.cdp_status_var.set("Tappo уже запущен через Companion · ожидаю подключения")
                self.dialogs.showinfo("Wuwa Tappo уже запущен", "Tappo уже запущен через Companion. Дождись подключения или проверь статус выше.", parent=self.root)
            else:
                self.cdp_status_var.set("Tappo уже запущен отдельно · подтверди перезапуск")
                self.dialogs.showwarning(
                    "Сначала закрой Wuwa Tappo",
                    "Сейчас Tappo уже открыт. Чтобы перезапустить его, используй подтверждение, которое Companion показывает при обнаружении внешнего запуска.",
                    parent=self.root,
                )
            return

        executable = Path(self.tappo_exe_path).expanduser() if self.tappo_exe_path else None
        if executable is None or not executable.is_file():
            self.cdp_status_var.set("Выбери WuwaTappo.exe в открывшемся окне…")
            write_launch_log("Путь к WuwaTappo.exe не сохранён или недействителен; открываю диалог выбора")
            try:
                self.root.lift()
                self.root.update_idletasks()
            except tk.TclError:
                pass
            if not self.choose_tappo_executable(show_confirmation=False):
                self.cdp_status_var.set("Запуск отменён · файл WuwaTappo.exe не выбран")
                write_launch_log("Пользователь не выбрал файл WuwaTappo.exe")
                return
            executable = Path(self.tappo_exe_path).expanduser() if self.tappo_exe_path else None
        if executable is None or not executable.is_file():
            self.cdp_status_var.set("Не найден выбранный файл WuwaTappo.exe")
            write_launch_log("После выбора путь к WuwaTappo.exe недействителен")
            return

        write_launch_log("Выбран EXE: " + str(executable))
        helper = app_resource_path("Launch_Tappo_Elevated.ps1")
        if not helper.is_file():
            self.cdp_status_var.set("Не найден Launch_Tappo_Elevated.ps1 · распакуй архив полностью")
            write_launch_log("Не найден PowerShell-helper: " + str(helper))
            self.dialogs.showerror(
                "Не найден компонент запуска",
                f"В комплекте Companion отсутствует Launch_Tappo_Elevated.ps1. Распакуй полный архив версии {VERSION}.",
                parent=self.root,
            )
            return

        self.launch_pending = True
        try:
            port = get_dynamic_loopback_port()
            status_dir = settings_path().parent / "launch_status"
            status_dir.mkdir(parents=True, exist_ok=True)
            status_path = status_dir / (uuid.uuid4().hex + ".json")
            diagnostic_path = helper_log_path(port)
            diagnostics = getattr(self, "session_helper_diagnostics", None)
            if diagnostics is None:
                diagnostics = []
                self.session_helper_diagnostics = diagnostics
            diagnostics.append((diagnostic_path, Path(str(status_path) + ".trace")))
            # The elevated helper may fail before its first PowerShell line is
            # executed (for example, script host/UAC startup failure). Create
            # its existing fallback trace in the user-writable status folder
            # before dispatch so every attempt has a diagnostic artifact.
            helper_fallback_trace = Path(str(status_path) + ".trace")
            helper_fallback_trace.write_text(
                f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Companion dispatched elevated helper; "
                f"port={port}; executable={executable.resolve()}; expectedHelperLog={diagnostic_path}\n",
                encoding="utf-8",
            )
            helper_parameters = {
                "ExecutablePath": str(executable.resolve()),
                "Port": port,
                "StatusPath": str(status_path),
                "DiagnosticPath": str(diagnostic_path),
                **({"CloseProcessIds": ",".join(str(int(pid)) for pid in close_existing_process_ids if int(pid) > 0)}
                   if close_existing_process_ids else {}),
            }
            params = build_powershell_encoded_arguments(
                helper,
                helper_parameters,
                helper_fallback_trace,
                diagnostic_path,
                status_path,
            )
            self.cdp_status_var.set(
                "Ожидаю подтверждение UAC Windows…" if not close_existing_process_ids
                else "Ожидаю UAC · затем штатно закрою старый экземпляр Tappo…"
            )
            self.root.update_idletasks()
            write_launch_log(
                f"Запускаю PowerShell-helper; порт={port}; status={status_path}; "
                f"helperLog={diagnostic_path}; fallbackTrace={helper_fallback_trace}"
            )
            # Never use the game's drive as the elevated process working directory:
            # mapped/network drives can be absent from the UAC token. The helper
            # switches to the game's folder itself only when starting Tappo.
            shell_execute_elevated(
                powershell_executable(),
                params,
                str(helper.parent),
                startup_markers=[diagnostic_path, helper_fallback_trace, status_path],
                startup_timeout=10.0,
            )
            write_launch_log("ShellExecuteEx вернул успех; повышенный helper подтвердил старт")
        except PermissionError as exc:
            self.launch_pending = False
            try:
                status_path.unlink(missing_ok=True)
            except (OSError, UnboundLocalError):
                pass
            write_launch_log("UAC отменён: " + str(exc))
            self.dialogs.showinfo("Запуск отменён", str(exc), parent=self.root)
            self.cdp_status_var.set("Запуск отменён · Wuwa Tappo не запускался")
            self._refresh_tappo_launch_controls()
            return
        except (OSError, ValueError) as exc:
            self.launch_pending = False
            try:
                status_path.unlink(missing_ok=True)
            except (OSError, UnboundLocalError):
                pass
            write_launch_log("Не удалось вызвать PowerShell-helper: " + repr(exc))
            self.dialogs.showerror("Не удалось запустить Wuwa Tappo", str(exc), parent=self.root)
            self.cdp_status_var.set("Не удалось вызвать helper · " + str(exc)[:100])
            self._refresh_tappo_launch_controls()
            return
        except Exception as exc:
            self.launch_pending = False
            try:
                status_path.unlink(missing_ok=True)
            except (OSError, UnboundLocalError):
                pass
            detail = f"{type(exc).__name__}: {exc}"
            write_launch_log("Неожиданная ошибка подготовки elevated helper: " + detail)
            self.dialogs.showerror("Ошибка подготовки запуска", detail, parent=self.root)
            self.cdp_status_var.set("Ошибка подготовки запуска · " + detail[:100])
            self._refresh_tappo_launch_controls()
            return

        self.launch_pending = False
        self.tappo_started_by_companion = True
        self.tappo_process = None  # The elevated PowerShell helper owns the Tappo process.
        self.launch_status_path = status_path
        self.launch_diagnostic_path = diagnostic_path
        self.launch_fallback_trace_path = helper_fallback_trace
        self.launch_cdp_port = port
        self.launch_started_at = time.monotonic()
        self.tappo_seen_running = False
        self.cdp_port = None
        self.cdp_status_var.set("Подтверждение UAC получено · проверяю запуск Tappo и CDP…")
        write_launch_log("UAC принят; Companion начал проверять состояние процесса и CDP")
        self.cdp_updated_var.set("Временная настройка HKLM будет удалена после закрытия Tappo")
        self._refresh_tappo_launch_controls()
        self._save_settings()

    # ----------------------------- settings --------------------------------
    def _load_settings(self) -> None:
        try:
            data = json.loads(settings_path().read_text(encoding="utf-8"))
            interval = int(data.get("interval_ms", DEFAULT_INTERVAL_MS))
            interval = max(MIN_INTERVAL_MS, min(MAX_INTERVAL_MS, interval))
            self.interval_var.set(str(interval))
            self.require_tappo_var.set(bool(data.get("require_tappo", True)))
            self.auto_farm_on_start_var.set(bool(data.get("auto_farm_on_start", False)))
            self._restart_tappo_after_update_pending = data.get("restart_tappo_after_update") is True
            # v1.7.0 changed the persisted key and accidentally treated missing legacy
            # settings as permission. Migrate safely and require a fresh opt-in
            # for settings written by v1.7.0/v1.7.1.
            self.auto_install_updates_var.set(auto_install_updates_enabled_from_settings(data))
            saved_language = str(data.get("language", "ru")).strip().casefold()
            self.locale = "en" if saved_language in {"en", "english"} else "ru"
            self.language_var.set("English" if self.locale == "en" else "Русский")
            saved_key = str(data.get("hotkey_key", "End"))
            try:
                saved_modifiers = int(data.get("hotkey_modifiers", 0)) & (MOD_CONTROL | MOD_ALT | MOD_SHIFT)
            except (TypeError, ValueError):
                saved_modifiers = 0
            saved_vk = hotkey_keysym_to_vk(saved_key)
            if saved_vk is not None:
                self.hotkey_key = saved_key
                self.hotkey_vk = saved_vk
                self.hotkey_modifiers = saved_modifiers
                display = format_hotkey(saved_key, saved_modifiers)
                self.hotkey_display_var.set(display)
                self.hotkey_summary_var.set(f"Клавиша {display}")
            # ui_scale is now derived from the current window size. Ignore the
            # legacy manually-saved value from older releases.
            self.ui_scale = 1.0
            saved_autostart = data.get("autostart_command")
            self.autostart_command = saved_autostart if isinstance(saved_autostart, str) else None
            tappo_exe = data.get("tappo_exe_path")
            if isinstance(tappo_exe, str) and tappo_exe.strip():
                self.tappo_exe_path = tappo_exe.strip()
            mode = data.get("mode", MODE_BOTH)
            self.mode_var.set(mode if mode in VALID_MODES else MODE_BOTH)
            target = data.get("target")
            if isinstance(target, list) and len(target) == 2:
                x, y = target
                if isinstance(x, int) and isinstance(y, int):
                    self.target = (x, y)
                    self.target_var.set(f"X: {x}    Y: {y}")
        except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
            pass
        for variable in tuple(self._localized_vars):
            variable.retranslate()
        if IS_WINDOWS:
            try:
                registered = read_autostart_command()
                current_command = build_autostart_command()
                if registered == current_command:
                    # Repair a missing/corrupted local bootstrap without changing
                    # the user's per-user startup registration.
                    write_autostart_launcher()
                    self.autostart_var.set(True)
                elif registered and self.autostart_command and registered == self.autostart_command:
                    # Migrate only the exact command previously saved by Companion.
                    self.autostart_command = set_autostart_enabled(
                        True, expected_command=registered
                    )
                    self._save_settings()
                    self.autostart_var.set(True)
                else:
                    self.autostart_var.set(False)
            except (OSError, RuntimeError):
                self.autostart_var.set(False)

    def _get_interval(self) -> int:
        try:
            value = int(self.interval_var.get().strip())
        except ValueError as exc:
            raise ValueError("Укажи целое число миллисекунд.") from exc
        if not MIN_INTERVAL_MS <= value <= MAX_INTERVAL_MS:
            raise ValueError(f"Интервал должен быть от {MIN_INTERVAL_MS} до {MAX_INTERVAL_MS} мс.")
        return value

    def _save_settings(self) -> None:
        if not hasattr(self, "interval_var"):
            return
        try:
            try:
                interval = self._get_interval()
            except ValueError:
                interval = DEFAULT_INTERVAL_MS
            data = {
                "interval_ms": interval,
                "target": list(self.target) if self.target is not None else None,
                "require_tappo": bool(self.require_tappo_var.get()),
                "mode": self.mode_var.get() if self.mode_var.get() in VALID_MODES else MODE_BOTH,
                "tappo_exe_path": self.tappo_exe_path,
                "auto_farm_on_start": bool(self.auto_farm_on_start_var.get()),
                "restart_tappo_after_update": bool(self._restart_tappo_after_update_pending),
                "auto_install_updates": bool(self.auto_install_updates_var.get()),
                "auto_install_updates_opt_in": bool(self.auto_install_updates_var.get()),
                "auto_install_updates_opt_out": not bool(self.auto_install_updates_var.get()),
                "auto_install_updates_safe_default_migrated": True,
                "language": self.locale,
                # Keep the legacy config key fixed to light for older builds/tools.
                "theme": "Основная белая тема",
                "hotkey_key": self.hotkey_key,
                "hotkey_modifiers": self.hotkey_modifiers,
                "ui_scale": max(0.85, min(1.25, float(self.ui_scale))),
                "autostart_command": self.autostart_command,
            }
            path = settings_path()
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        except (OSError, tk.TclError):
            pass

    def _on_autostart_change(self) -> None:
        requested = bool(self.autostart_var.get())
        try:
            command = set_autostart_enabled(requested, self.autostart_command)
            self.autostart_command = command if requested else None
            self._save_settings()
            if requested:
                self.dialogs.showinfo(
                    "Автозапуск включён",
                    "Wuwa Tappo Companion добавлен в автозагрузку Windows. Его состояние можно увидеть в Диспетчере задач → Автозагрузка приложений.",
                    parent=self.root,
                )
        except Exception as exc:
            self.autostart_var.set(not requested)
            self.dialogs.showerror("Не удалось изменить автозапуск", str(exc), parent=self.root)

    def _on_auto_farm_start_change(self) -> None:
        self._save_settings()
        if not self.auto_farm_on_start_var.get():
            self.auto_farm_start_pending = False

    def _on_language_change(self, _event=None) -> None:
        # Apply the selected locale and rebuild the visible controls.
        selected = str(self.language_var.get()).strip().casefold()
        self.locale = "en" if selected in {"en", "english"} else "ru"
        self.language_var.set("English" if self.locale == "en" else "Русский")
        self._save_settings()
        for variable in tuple(self._localized_vars):
            variable.retranslate()
        self._build_ui()
        if self.running:
            self._restore_running_controls()
        return "break"

    def _resume_tappo_after_update(self) -> None:
        """Restore Tappo through its normal elevated launcher after Companion updates."""
        if self.closing or not self._restart_tappo_after_update_pending:
            return

        process_ids = get_tappo_process_ids()
        if is_tappo_running() and not process_ids:
            self.cdp_status_var.set(
                "После обновления не удалось определить процесс Tappo · перезапуск не выполнен"
            )
            write_launch_log(
                "Не удалось определить PID Wuwa Tappo для восстановления после обновления"
            )
            self.dialogs.showwarning(
                "Не удалось перезапустить Wuwa Tappo",
                "Companion обновился, но Windows не вернула PID запущенного Tappo. "
                "Я оставляю его открытым. Закрой Tappo вручную и нажми "
                "«Запустить Wuwa Tappo» в Companion.",
                parent=self.root,
            )
            return

        self.auto_farm_start_pending = bool(self.auto_farm_on_start_var.get())
        if process_ids:
            self.cdp_status_var.set("Перезапускаю Wuwa Tappo после обновления Companion…")
            write_launch_log(
                "Перезапускаю Wuwa Tappo после обновления; PID="
                + ",".join(str(pid) for pid in process_ids)
            )
            self.launch_tappo(close_existing_process_ids=process_ids)
        else:
            self.cdp_status_var.set("Запускаю Wuwa Tappo после обновления Companion…")
            write_launch_log("Tappo был открыт до обновления, но уже закрылся; запускаю заново")
            self.launch_tappo()

        # launch_tappo() completes the elevated-helper handshake synchronously
        # and clears launch_pending before returning. A non-None CDP port is the
        # durable signal that the helper accepted this launch request.
        if self.launch_cdp_port is not None:
            self._restart_tappo_after_update_pending = False
            self._save_settings()
        else:
            self.auto_farm_start_pending = False
            write_launch_log(
                "Не удалось подтвердить запуск Tappo после обновления; "
                "флаг восстановления сохранён для следующего запуска Companion"
            )

    def _begin_auto_farm_on_start(self) -> None:
        if self.closing or not self.auto_farm_on_start_var.get():
            return
        if self.running:
            return
        self.auto_farm_start_pending = True
        if self.external_tappo_restart_pending:
            self.cdp_status_var.set("Ожидаю перезапуска Tappo через Companion перед запуском автофарма")
            return
        if is_tappo_running():
            # The regular process monitor will ask whether to restart this external
            # instance. Keep the auto-farm request pending until the CDP session is ready.
            self.auto_farm_start_pending = True
            self.cdp_status_var.set(
                "Обнаружен уже запущенный Tappo · ожидаю решения о перезапуске через Companion"
            )
            return
        if not self.tappo_exe_path or not Path(self.tappo_exe_path).is_file():
            self.dialogs.showinfo(
                "Нужно выбрать Wuwa Tappo",
                "Для автоматического запуска автофарма сначала выбери файл WuwaTappo.exe. После выбора Companion запустит Tappo и дождётся подключения.",
                parent=self.root,
            )
            if not self.choose_tappo_executable(show_confirmation=False):
                self.auto_farm_start_pending = False
                return
        self.launch_tappo()
        if self.launch_cdp_port is None:
            self.auto_farm_start_pending = False

    def _complete_auto_farm_start(self) -> None:
        if self.closing or not self.auto_farm_on_start_var.get():
            return
        if not self.cdp_logged_in or self.running:
            return
        self.auto_farm_start_pending = False
        self.start()

    def _on_mode_change(self) -> None:
        mode = self.mode_var.get()
        if mode not in VALID_MODES:
            mode = MODE_BOTH
            self.mode_var.set(mode)
        clicker_enabled, collector_enabled = mode_features(mode)
        if mode == MODE_BOTH:
            hint = "Автокликер набирает клики, автофарм параллельно собирает сундуки. Курсор занят кликами."
            button_text = "ЗАПУСТИТЬ АВТОФАРМ + АВТОКЛИКЕР"
        elif mode == MODE_FARM_ONLY:
            hint = "Только сбор готовых сундуков. Companion не двигает мышь и не генерирует клики — можно работать за компьютером."
            button_text = "ЗАПУСТИТЬ ТОЛЬКО АВТОФАРМ"
        else:
            hint = "Только накопление кликов. Автоматическое открытие сундуков отключено; физический способ может занимать курсор."
            button_text = "ЗАПУСТИТЬ ТОЛЬКО АВТОКЛИКЕР"
        if hasattr(self, "mode_hint_var"):
            self.mode_hint_var.set(hint)
        if hasattr(self, "start_button") and not self.running:
            self.start_button.configure(text=button_text, bg=self.palette.get("button", "#995E3F"),
                                         fg=self.palette.get("button_text", "#FFF0D1"))
        for radio in getattr(self, "mode_buttons", []):
            radio.configure(state="disabled" if self.running else "normal")
        for value, widgets in getattr(self, "mode_card_frames", {}).items():
            pill, detail_card, radio = widgets
            selected = value == mode
            detail_fill = self.palette["accent"] if selected else self.palette["panel_alt"]
            selection_outline = self.palette.get("selection_outline", self.palette["button"])
            pill.configure(
                bg=self.palette["accent"] if selected else self.palette["panel_alt"],
                outline=selection_outline if selected else self.palette["outline"],
            )
            detail_card.configure(
                bg=detail_fill, fill=detail_fill,
                outline=selection_outline if selected else self.palette["outline"],
            )
            radio.configure(
                bg=self.palette["accent"] if selected else self.palette["panel_alt"],
                fg=self.palette["button"] if selected else self.palette["text"],
                activebackground=self.palette["accent"] if selected else self.palette["panel_alt"],
                selectcolor=self.palette["accent_edge"] if selected else self.palette["accent"],
            )
            for child in detail_card.winfo_children():
                child.configure(bg=detail_fill)
                if isinstance(child, tk.Label):
                    original_fg = getattr(child, "_mode_unselected_fg", child.cget("fg"))
                    child._mode_unselected_fg = original_fg
                    child.configure(fg=self.palette["text"] if selected else original_fg)
        self._update_target_controls()
        if not self.running:
            if not clicker_enabled:
                self.status_var.set("Автокликер выключен в выбранном режиме")
            if not collector_enabled:
                self.chest_auto_status_var.set("Автосбор отключён в выбранном режиме")
        self._save_settings()

    def _update_target_controls(self) -> None:
        if self.target_select_button is None or self.target_clear_button is None:
            return
        clicker_enabled = self.mode_var.get() != MODE_FARM_ONLY
        enabled = not self.running and clicker_enabled
        state = "normal" if enabled else "disabled"
        self.target_select_button.configure(state=state)
        self.target_clear_button.configure(state=state)
        if hasattr(self, "interval_entry"):
            self.interval_entry.configure(state=state)
        if self.target is None:
            label = "Точка не выбрана · CDP определит чибика автоматически"
        else:
            label = f"Точка автокликера: X {self.target[0]} · Y {self.target[1]}"
        if not clicker_enabled:
            label = "Точка и интервал не используются · курсор свободен"
        self.target_var.set(label)

    # ------------------------------- monitor --------------------------------
    def _monitor_tick(self) -> None:
        if self.closing:
            return
        now = time.monotonic()
        # Process and click-file checks are deliberately independent.
        process_running = is_tappo_running()
        self.tappo_running = process_running
        if process_running:
            if (not self.tappo_started_by_companion and self.launch_cdp_port is None
                    and not self.launch_pending and not self.external_tappo_restart_pending
                    and not self.external_tappo_prompted
                    and not getattr(self, "_restart_tappo_after_update_pending", False)):
                self._prompt_external_tappo_restart()
        elif (self.last_tappo_process_running and self.launch_cdp_port is None
              and not self.launch_pending):
            self.external_tappo_prompted = False
            self.tappo_started_by_companion = False
            self.launch_feedback_active = False
        self.last_tappo_process_running = process_running
        if self.launch_cdp_port is not None:
            launch_status = None
            if self.launch_status_path is not None and self.launch_status_path.is_file():
                try:
                    launch_status = json.loads(self.launch_status_path.read_text(encoding="utf-8"))
                except (OSError, ValueError, TypeError):
                    launch_status = None
            status_kind = launch_status.get("status") if isinstance(launch_status, dict) else None
            close_failed = status_kind == "close-failed"
            bootstrap_failed = (
                status_kind == "error"
                and isinstance(launch_status, dict)
                and launch_status.get("stage") == "powershell-bootstrap"
            )
            if (bootstrap_failed or (not process_running and status_kind in {"error", "exited"}) or close_failed):
                if status_kind in {"error", "close-failed"}:
                    launch_error = str(launch_status.get("error") or "Неизвестная ошибка запуска")[:180]
                    prefix = "Не удалось штатно закрыть Tappo · " if close_failed else "Ошибка запуска Wuwa Tappo · "
                    self.cdp_status_var.set(prefix + launch_error)
                    write_launch_log("PowerShell-helper сообщил ошибку: " + launch_error)
                else:
                    exit_code = launch_status.get("exitCode", "неизвестен")
                    self.cdp_status_var.set(f"Wuwa Tappo завершился · код выхода {exit_code}")
                    write_launch_log(f"PowerShell-helper завершился; exitCode={exit_code}")
                self.launch_cdp_port = None
                self.launch_started_at = None
                self.tappo_seen_running = False
                self.tappo_started_by_companion = False
                if self.launch_status_path is not None:
                    try:
                        self.launch_status_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    self.launch_status_path = None
                self.launch_diagnostic_path = None
                self.launch_fallback_trace_path = None
            elif process_running:
                self.tappo_seen_running = True
            elif self.tappo_seen_running:
                self.launch_cdp_port = None
                self.launch_started_at = None
                self.tappo_seen_running = False
                self.tappo_process = None
                if self.launch_status_path is not None:
                    try:
                        self.launch_status_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                    self.launch_status_path = None
                self.launch_diagnostic_path = None
                self.launch_fallback_trace_path = None
                self.cdp_port = None
                self.cdp_state = None
                self.cdp_logged_in = False
                self.launch_feedback_active = True
                self.cdp_status_var.set("Wuwa Tappo закрыт · временное подключение завершено")
            elif (self.launch_started_at is not None
                  and now - self.launch_started_at > 90.0):
                self.launch_cdp_port = None
                self.launch_started_at = None
                self.tappo_process = None
                self.tappo_started_by_companion = False
                launch_error = None
                if self.launch_status_path is not None:
                    try:
                        if self.launch_status_path.is_file():
                            launch_error = json.loads(self.launch_status_path.read_text(encoding="utf-8")).get("error")
                            self.launch_status_path.unlink(missing_ok=True)
                    except (OSError, ValueError, TypeError):
                        pass
                    self.launch_status_path = None
                if launch_error:
                    self.cdp_status_var.set("Не удалось запустить Tappo · " + str(launch_error)[:140])
                else:
                    diagnostic_hint = str(self.launch_diagnostic_path) if self.launch_diagnostic_path else str(log_session_path())
                    fallback_hint = str(self.launch_fallback_trace_path) if self.launch_fallback_trace_path else "резервный trace не создан"
                    self.cdp_status_var.set("Нет ответа helper · журнал запуска сохранён")
                    write_launch_log(
                        "Файл состояния helper не получен. Диагностика helper: "
                        + diagnostic_hint + "; резервный trace: " + fallback_hint
                    )
                write_launch_log("Тайм-аут Companion; статус helper=" + (str(launch_error) if launch_error else "не записан"))
                self.launch_diagnostic_path = None
                self.launch_fallback_trace_path = None
        if process_running and self.launch_cdp_port is None:
            self.launch_feedback_active = False
        if process_running:
            self.tappo_state_var.set("Оригинальный Wuwa Tappo запущен")
            self.tappo_state_label.configure(fg=self.palette.get("good", "#16803c"))
            self.monitor_dot.configure(fg=self.palette.get("good", "#22a06b"))
        else:
            self.tappo_state_var.set("Wuwa Tappo не запущен")
            self.tappo_state_label.configure(fg=self.palette.get("warning", "#b54708"))
            self.monitor_dot.configure(fg=self.palette.get("warning", "#d97706"))
        self._refresh_tappo_launch_controls()

        snapshot = find_click_file()
        if snapshot is not None:
            self.snapshot = snapshot
            self.clicks_var.set(f"{snapshot.count:,}".replace(",", " "))
            modified = snapshot.modified_ns / 1_000_000_000
            stamp = time.strftime("%H:%M:%S", time.localtime(modified))
            age = max(0, int(time.time() - modified))
            if age < 10:
                freshness = "только что"
            elif age < 60:
                freshness = f"{age} сек. назад"
            else:
                freshness = f"{age // 60} мин. назад"
            self.updated_var.set(f"Файл обновлён: {stamp} · {freshness}")
        else:
            self.snapshot = None
            self.clicks_var.set("—")
            self.updated_var.set("Войди в оригинальный Tappo и проверь наличие локального профиля Global")

        if self.running and not process_running:
            self.stop(show_message=False)
            self.status_var.set("Остановлено: Wuwa Tappo закрыт")

        if getattr(sys, "frozen", False):
            self._try_install_pending_exe_update()
        else:
            self._try_install_pending_update()
        self.root.after(POLL_MS, self._monitor_tick)

    # --------------------------- target picker -----------------------------
    def choose_target(self) -> None:
        if self.running or self.mode_var.get() == MODE_FARM_ONLY:
            return
        self.root.withdraw()
        self.root.after(180, self._open_picker)

    def _open_picker(self) -> None:
        if self.closing:
            return
        x, y, width, height = get_virtual_screen()
        overlay = tk.Toplevel(self.root)
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        overlay.attributes("-alpha", 0.34)
        overlay.configure(bg="#172b4d", cursor="crosshair")
        overlay.geometry(f"{width}x{height}{x:+d}{y:+d}")

        panel = tk.Frame(overlay, bg="#ffffff", padx=24, pady=16)
        panel.place(relx=0.5, rely=0.08, anchor="n")
        self._smart_label(panel, text="Кликни по области питомца Wuwa Tappo",
                 bg="#ffffff", fg="#172235", font=("Segoe UI", 15, "bold")).pack()
        self._smart_label(panel, text="Esc — отмена выбора",
                 bg="#ffffff", fg="#667085", font=("Segoe UI", 10)).pack(pady=(5, 0))

        def capture(_event=None) -> None:
            if not IS_WINDOWS:
                return
            point = POINT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                return
            self.target = (int(point.x), int(point.y))
            self.target_var.set(f"X: {point.x}    Y: {point.y}")
            self._save_settings()
            overlay.destroy()
            self.root.deiconify()
            self.root.lift()

        def cancel(_event=None) -> None:
            overlay.destroy()
            self.root.deiconify()
            self.root.lift()

        overlay.bind("<Button-1>", capture)
        overlay.bind("<Escape>", cancel)
        panel.bind("<Button-1>", capture)
        for child in panel.winfo_children():
            child.bind("<Button-1>", capture)
        overlay.focus_force()

    def clear_target(self) -> None:
        if self.running or self.mode_var.get() == MODE_FARM_ONLY:
            return
        self.target = None
        self._update_target_controls()
        self._save_settings()

    # ------------------------------ clicker --------------------------------
    def _apply_hotkey(self, key_name: str, virtual_key: int, modifiers: int,
                      log_action: str = "changed") -> None:
        """Apply, display and persist one normalized global hotkey."""
        modifiers &= MOD_CONTROL | MOD_ALT | MOD_SHIFT
        self.hotkey_key = key_name
        self.hotkey_vk = virtual_key
        self.hotkey_modifiers = modifiers
        display = format_hotkey(key_name, modifiers)
        self.hotkey_display_var.set(display)
        self.hotkey_summary_var.set(f"Клавиша {display}")
        self.hotkey_var.set(f"{display} — глобальная остановка Companion")
        self._save_settings()
        write_launch_log(
            f"Hotkey {log_action}: {display}; vk=0x{virtual_key:02X}; modifiers=0x{modifiers:02X}"
        )

    def _reset_hotkey(self) -> None:
        if self.running:
            self.dialogs.showinfo(
                "Сначала останови работу",
                "Горячую клавишу можно менять после остановки Companion.",
                parent=self.root,
            )
            return
        self._apply_hotkey("End", VK_END, 0, log_action="reset to default")

    def _choose_hotkey(self) -> None:
        if self.running:
            self.dialogs.showinfo("Сначала останови работу",
                "Горячую клавишу можно менять после остановки Companion.", parent=self.root)
            return
        p = self.palette
        dialog = tk.Toplevel(self.root)
        dialog.title("Выбор горячей клавиши")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.configure(bg=p["body"])
        dialog.geometry("390x190")
        outer = RoundedFrame(dialog, fill=p["panel"], outside=p["body"],
                             outline=p["outline"], radius=18, padx=18, pady=16)
        outer.pack(fill="both", expand=True, padx=9, pady=9)
        self._smart_label(outer, text="Нажми нужную клавишу или комбинацию",
                 bg=p["panel"], fg=p["text"], font=self._ui_font(12, "bold"),
                 wraplength=330, justify="center").pack(fill="x")
        capture_var = self._localized_var("Ожидаю нажатие…")
        self._smart_label(outer, textvariable=capture_var, bg=p["panel_alt"], fg=p["button"],
                 font=self._ui_font(16, "bold"), padx=12, pady=12).pack(fill="x", pady=(12, 8))
        self._smart_label(outer, text="Можно использовать Ctrl, Alt или Shift. Esc — отмена.",
                 bg=p["panel"], fg=p["muted"], font=self._ui_font(8),
                 wraplength=330, justify="center").pack(fill="x")

        modifier_keys = {"Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"}
        def capture(event):
            keysym = event.keysym
            if keysym == "Escape":
                dialog.destroy()
                return "break"
            if keysym in modifier_keys:
                capture_var.set("Теперь нажми основную клавишу…")
                return "break"
            virtual_key = hotkey_keysym_to_vk(keysym)
            if virtual_key is None:
                capture_var.set(f"Клавиша «{keysym}» не поддерживается. Попробуй другую.")
                return "break"
            modifiers = tkinter_state_to_hotkey_modifiers(event.state)
            key_name = keysym.upper() if len(keysym) == 1 else keysym
            self._apply_hotkey(key_name, virtual_key, modifiers)
            dialog.destroy()
            return "break"
        dialog.bind("<KeyPress>", capture)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.grab_set()
        dialog.focus_force()
        dialog.after(80, dialog.focus_force)

    def _start_hotkey(self) -> bool:
        if not IS_WINDOWS:
            self.dialogs.showerror("Только Windows", "AFK-фарм доступен в Windows 10/11.", parent=self.root)
            return False
        if self.hotkey_thread is not None and self.hotkey_thread.is_alive():
            if self.hotkey_thread_id is not None:
                user32.PostThreadMessageW(self.hotkey_thread_id, WM_QUIT, 0, 0)
            self.hotkey_thread.join(timeout=1.0)
            if self.hotkey_thread.is_alive():
                self.dialogs.showerror("Горячая клавиша занята",
                    "Предыдущий обработчик горячей клавиши ещё не завершился.", parent=self.root)
                return False
        self.hotkey_ready.clear()
        self.hotkey_registered = False
        self.hotkey_thread_id = None
        modifiers = self.hotkey_modifiers | MOD_NOREPEAT
        virtual_key = self.hotkey_vk
        self.hotkey_thread = threading.Thread(
            target=self._hotkey_worker, args=(modifiers, virtual_key),
            name="GlobalStopHotkey", daemon=True)
        self.hotkey_thread.start()
        if not self.hotkey_ready.wait(timeout=1.0) or not self.hotkey_registered:
            if self.hotkey_thread_id is not None:
                user32.PostThreadMessageW(self.hotkey_thread_id, WM_QUIT, 0, 0)
            self.hotkey_thread_id = None
            display = self.hotkey_display_var.get()
            self.dialogs.showerror(
                "Не удалось зарегистрировать горячую клавишу",
                f"Комбинация {display} уже занята другой программой или Windows отказала в регистрации. Выбери другую комбинацию в настройках.",
                parent=self.root,
            )
            return False
        display = self.hotkey_display_var.get()
        self.hotkey_var.set(f"{display} — немедленная остановка AFK-фарма")
        return True

    def start(self) -> None:
        if self.running:
            return
        if not IS_WINDOWS:
            self.dialogs.showerror("Только Windows", "AFK-фарм доступен в Windows 10/11.", parent=self.root)
            return
        if not self.tappo_running:
            self.dialogs.showinfo("Wuwa Tappo не запущен", "Сначала запусти оригинальный Wuwa Tappo.", parent=self.root)
            return

        mode = self.mode_var.get()
        if mode not in VALID_MODES:
            mode = MODE_BOTH
            self.mode_var.set(mode)
        run_clicker, run_collector = mode_features(mode)

        # Chest collection needs a live, authenticated local CDP connection.
        # A physical clicker-only session can work without CDP when a screen
        # target is selected; CDP remains an optional fallback in that case.
        cdp_ready = isinstance(self.cdp_state, dict) and bool(self.cdp_state.get("logged_in"))
        if mode_requires_cdp(mode) and not cdp_ready:
            self.dialogs.showinfo(
                "Нет подключения к Tappo",
                "Для автофарма сундуков запусти Wuwa Tappo кнопкой в верхнем блоке Companion и войди в аккаунт. Дождись статуса «Подключено к оригинальному Tappo» и попробуй снова.",
                parent=self.root,
            )
            return
        if run_clicker and not cdp_ready and self.target is None:
            self.dialogs.showinfo(
                "Нужен способ клика",
                "Для автокликера без CDP выбери экранную точку на чибике. Либо запусти Tappo кнопкой в Companion — тогда Companion сам найдёт питомца.",
                parent=self.root,
            )
            return

        interval_ms = DEFAULT_INTERVAL_MS
        if run_clicker:
            try:
                interval_ms = self._get_interval()
            except ValueError as exc:
                self.dialogs.showerror("Некорректный интервал", str(exc), parent=self.root)
                return
        if not self._start_hotkey():
            return

        self._save_settings()
        self.active_mode = mode
        self.click_count = 0
        self.session_count_var.set("Отправлено Companion: 0" if run_clicker else "Автокликер выключен")
        self.running = True
        self.stop_event.clear()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.interval_entry.configure(state="disabled")
        self._update_target_controls()
        for radio in self.mode_buttons:
            radio.configure(state="disabled")
        self.hotkey_var.set(f"{self.hotkey_display_var.get()} — остановить выбранные задачи Companion")

        if run_clicker and run_collector:
            self.status_var.set("Автокликер работает · курсор используется для кликов")
            self.chest_auto_status_var.set("Автосбор включён · проверяю готовность сундуков")
            self.start_button.configure(text="АВТОФАРМ + АВТОКЛИКЕР РАБОТАЮТ")
        elif run_collector:
            self.status_var.set("Только автофарм · курсор свободен")
            self.chest_auto_status_var.set("Автосбор включён · клики не генерируются")
            self.start_button.configure(text="АВТОФАРМ РАБОТАЕТ · КУРСОР СВОБОДЕН")
        else:
            self.status_var.set("Только автокликер · сбор сундуков отключён")
            self.chest_auto_status_var.set("Автосбор сундуков отключён в этом режиме")
            self.start_button.configure(text="АВТОКЛИКЕР РАБОТАЕТ")

        self.root.iconify()
        if run_clicker:
            threading.Thread(
                target=self._click_worker,
                args=(self.target, interval_ms, self.cdp_port),
                name="TappoClickWorker", daemon=True,
            ).start()
        if run_collector:
            self.auto_chest_thread = threading.Thread(
                target=self._auto_chest_worker, name="TappoChestCollector", daemon=True
            )
            self.auto_chest_thread.start()

    def _queue_chest_status(self, message: str) -> None:
        try:
            self.root.after(0, self._set_chest_status, message)
        except tk.TclError:
            pass

    def _set_chest_status(self, message: str) -> None:
        if not self.closing:
            self.chest_auto_status_var.set(message)

    def _auto_chest_worker(self) -> None:
        """Run chest collection without moving the system cursor."""
        if IS_WINDOWS:
            # Keep the computer awake while chest monitoring runs, but do not
            # force the display to stay on in farm-only mode.
            kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        try:
            self._auto_chest_loop()
        finally:
            if IS_WINDOWS:
                kernel32.SetThreadExecutionState(ES_CONTINUOUS)

    def _auto_chest_loop(self) -> None:
        """Collect ready native chests and report each confirmed stage."""
        attempts = {"lower": 0, "upper": 0}
        last_attempt = {"lower": 0.0, "upper": 0.0}
        pending = {}
        ready_since = {"lower": None, "upper": None}
        observed_state = {"lower": None, "upper": None}
        paused_sides = set()
        awaiting_reset = set()
        last_status = ""

        def report(message: str, *, log_event: bool = False) -> None:
            nonlocal last_status
            if log_event:
                write_launch_log("Автосбор: " + message)
            if message != last_status:
                last_status = message
                self._queue_chest_status(message)

        while not self.stop_event.is_set():
            # CDP talks to Tappo's own WebView2; no window focus or cursor movement
            # is required for either observation or the native reward-button click.
            try:
                port, state, error = tappo_cdp.find_tappo_state(self.launch_cdp_port)
            except Exception as exc:
                report("Автосбор ждёт соединения с Tappo · " + str(exc)[:100])
                self.stop_event.wait(AFK_POLL_SECONDS)
                continue
            if state is None:
                ready_since["lower"] = None
                ready_since["upper"] = None
                report("Автосбор ждёт CDP: " + (error or "нет связи"))
                self.stop_event.wait(AFK_POLL_SECONDS)
                continue
            if not state.get("logged_in"):
                ready_since["lower"] = None
                ready_since["upper"] = None
                report("Автосбор приостановлен · войди в оригинальный Wuwa Tappo")
                self.stop_event.wait(AFK_POLL_SECONDS)
                continue

            balance = state.get("balance")
            consumed = state.get("consumed_clicks")
            now = time.monotonic()
            attempted_this_pass = False
            confirmed_this_pass = False
            ready_sides = []
            pending_waiting_side = None

            # Never overlap reward requests. A sent click is not success until a
            # timer transition or the matching consumed-click counter confirms it.
            for pending_side, pending_info in list(pending.items()):
                chest_value = state.get(f"{pending_side}_chest")
                pending_chest = chest_value if isinstance(chest_value, dict) else {}
                confirmation = tappo_cdp.chest_open_confirmation(
                    pending_chest.get("state"),
                    pending_info.get("consumed"),
                    consumed,
                    CHEST_CLICK_COST,
                )
                if confirmation:
                    pending.pop(pending_side, None)
                    attempts[pending_side] = 0
                    last_attempt[pending_side] = 0.0
                    paused_sides.discard(pending_side)
                    if pending_chest.get("state") == "ready":
                        # The global consumed counter is evidence of a spend, but
                        # this slot must still leave READY before another click.
                        awaiting_reset.add(pending_side)
                    report(
                        tappo_cdp.format_chest_collection_status(
                            pending_side, "success", detail=confirmation
                        ),
                        log_event=True,
                    )
                    confirmed_this_pass = True
                elif now - pending_info["at"] < CHEST_CONFIRM_SECONDS:
                    pending_waiting_side = pending_side
                else:
                    pending.pop(pending_side, None)
                    attempt_number = int(pending_info.get("attempt", attempts[pending_side]))
                    if attempt_number >= CHEST_MAX_ATTEMPTS:
                        paused_sides.add(pending_side)
                        report(
                            tappo_cdp.format_chest_collection_status(
                                pending_side,
                                "error",
                                attempt=attempt_number,
                                maximum=CHEST_MAX_ATTEMPTS,
                                detail="Tappo не подтвердил открытие за отведённое время",
                            ),
                            log_event=True,
                        )
                        report(
                            tappo_cdp.format_chest_collection_status(
                                pending_side, "paused", maximum=CHEST_MAX_ATTEMPTS
                            ),
                            log_event=True,
                        )
                    else:
                        report(
                            tappo_cdp.format_chest_collection_status(
                                pending_side,
                                "retry",
                                attempt=attempt_number + 1,
                                maximum=CHEST_MAX_ATTEMPTS,
                                detail="подтверждение не получено",
                            ),
                            log_event=True,
                        )

            if confirmed_this_pass:
                self.stop_event.wait(AFK_POLL_SECONDS)
                continue
            if pending_waiting_side is not None:
                report(
                    tappo_cdp.format_chest_collection_status(
                        pending_waiting_side, "confirming"
                    )
                )
                self.stop_event.wait(AFK_POLL_SECONDS)
                continue

            # Surface discovery and readiness transitions separately from the
            # click itself. Profile estimates never authorize a click.
            for side in ("lower", "upper"):
                chest_value = state.get(f"{side}_chest")
                chest = chest_value if isinstance(chest_value, dict) else {}
                chest_state = chest.get("state")
                if not isinstance(chest_state, str):
                    chest_state = "hidden"

                previous_state = observed_state[side]
                if chest_state != previous_state:
                    observed_state[side] = chest_state
                    if chest_state in {
                        "countdown", "profile-countdown", "profile-ready-hint",
                        "waiting-button", "ready", "disabled",
                    }:
                        if previous_state in {None, "hidden"}:
                            report(
                                tappo_cdp.format_chest_collection_status(side, "detected"),
                                log_event=True,
                            )
                        if chest_state in {"countdown", "profile-countdown"}:
                            report(
                                tappo_cdp.format_chest_collection_status(side, "waiting"),
                                log_event=True,
                            )
                        elif chest_state in {"profile-ready-hint", "waiting-button"}:
                            report(
                                tappo_cdp.format_chest_collection_status(side, "timer_elapsed"),
                                log_event=True,
                            )
                        elif chest_state == "ready":
                            report(
                                tappo_cdp.format_chest_collection_status(side, "ready"),
                                log_event=True,
                            )
                        elif chest_state == "disabled":
                            report(
                                f"Кнопка {self._side_title(side)} заблокирована · жду обновления состояния Tappo",
                                log_event=True,
                            )

                if chest_state == "ready":
                    ready_sides.append(side)
                    if ready_since[side] is None:
                        ready_since[side] = now
                else:
                    ready_since[side] = None
                    if chest_state in {"countdown", "waiting-button", "profile-countdown"}:
                        attempts[side] = 0
                        last_attempt[side] = 0.0
                        paused_sides.discard(side)
                    awaiting_reset.discard(side)

            # At most one collection request may be dispatched in each pass.
            for side in ("lower", "upper"):
                chest_value = state.get(f"{side}_chest")
                chest = chest_value if isinstance(chest_value, dict) else {}
                if chest.get("state") != "ready":
                    continue
                if side in awaiting_reset:
                    report(
                        f"{self._side_title(side).capitalize()} · Tappo списал клики, жду обновления таймера"
                    )
                    continue
                if ready_since[side] is None or now - ready_since[side] < CHEST_READY_GRACE_SECONDS:
                    continue
                if attempts[side] >= CHEST_MAX_ATTEMPTS or side in paused_sides:
                    if side not in paused_sides:
                        paused_sides.add(side)
                        report(
                            tappo_cdp.format_chest_collection_status(
                                side, "paused", maximum=CHEST_MAX_ATTEMPTS
                            ),
                            log_event=True,
                        )
                    continue
                if now - last_attempt[side] < CHEST_RETRY_SECONDS:
                    continue
                if not isinstance(balance, int) or isinstance(balance, bool):
                    report("Готовый сундук · Tappo пока не отдал баланс кликов")
                    continue
                if balance < CHEST_CLICK_COST:
                    if self.active_mode == MODE_FARM_ONLY:
                        report(
                            f"{self._side_title(side).capitalize()} готов · баланс ниже "
                            f"{CHEST_CLICK_COST:,}; жду пополнения".replace(",", " ")
                        )
                    else:
                        report(
                            f"{self._side_title(side).capitalize()} готов · коплю клики: "
                            f"нужно {CHEST_CLICK_COST:,}".replace(",", " ")
                        )
                    continue

                attempt_number = attempts[side] + 1
                report(
                    tappo_cdp.format_chest_collection_status(
                        side, "attempt",
                        attempt=attempt_number,
                        maximum=CHEST_MAX_ATTEMPTS,
                    ),
                    log_event=True,
                )
                try:
                    result = tappo_cdp.click_ready_chest(
                        port, CHEST_DOM_SIDE[side], CHEST_CLICK_COST
                    )
                except Exception as exc:
                    # A CDP timeout may occur after the page received the click.
                    # Wait for evidence before deciding whether another click is safe.
                    attempts[side] = attempt_number
                    last_attempt[side] = now
                    pending[side] = {
                        "at": now,
                        "consumed": consumed,
                        "attempt": attempt_number,
                        "uncertain": True,
                    }
                    report(
                        tappo_cdp.format_chest_collection_status(
                            side,
                            "error",
                            attempt=attempt_number,
                            maximum=CHEST_MAX_ATTEMPTS,
                            detail=("ошибка связи: " + " ".join(str(exc).split())[:70]
                                    + "; проверяю, не принял ли Tappo нажатие"),
                        ),
                        log_event=True,
                    )
                    attempted_this_pass = True
                    break

                result_status = result.get("status")
                if result_status == "clicked":
                    attempts[side] = attempt_number
                    last_attempt[side] = now
                    pending[side] = {
                        "at": now,
                        "consumed": consumed,
                        "attempt": attempt_number,
                        "uncertain": False,
                    }
                    report(
                        tappo_cdp.format_chest_collection_status(side, "confirming"),
                        log_event=True,
                    )
                    attempted_this_pass = True
                    break
                if result_status == "low_balance":
                    actual = result.get("balance")
                    shown = self._format_number(actual)
                    report(
                        f"Недостаточно кликов для {self._side_title(side)} · "
                        f"сейчас {shown}, нужно {CHEST_CLICK_COST:,}".replace(",", " ")
                    )
                elif result_status in {"cooldown", "no_button", "disabled", "button_hidden", "hidden"}:
                    # The read snapshot became stale between observation and action.
                    ready_since[side] = None
                    report(
                        f"{self._side_title(side).capitalize()} пока недоступен · "
                        "повторно проверяю таймер и штатную кнопку Tappo"
                    )
                elif result_status == "not_logged_in":
                    report("Автосбор приостановлен · Tappo просит войти в аккаунт")
                elif result_status == "no_balance":
                    report("Автосбор ждёт, пока Tappo покажет баланс кликов")
                else:
                    attempts[side] = attempt_number
                    last_attempt[side] = now
                    detail = (
                        str(result.get("error") or "неизвестный ответ Tappo")
                        if result_status == "page_error"
                        else f"неожиданный ответ: {result_status or 'пусто'}"
                    )
                    report(
                        tappo_cdp.format_chest_collection_status(
                            side,
                            "error",
                            attempt=attempt_number,
                            maximum=CHEST_MAX_ATTEMPTS,
                            detail=detail,
                        ),
                        log_event=True,
                    )
                    if attempts[side] >= CHEST_MAX_ATTEMPTS:
                        paused_sides.add(side)
                        report(
                            tappo_cdp.format_chest_collection_status(
                                side, "paused", maximum=CHEST_MAX_ATTEMPTS
                            ),
                            log_event=True,
                        )
                    attempted_this_pass = True
                    break

            if attempted_this_pass:
                pass
            elif pending:
                pending_side = next(iter(pending))
                report(
                    tappo_cdp.format_chest_collection_status(pending_side, "confirming")
                )
            elif ready_sides and all(
                attempts[side] >= CHEST_MAX_ATTEMPTS or side in paused_sides
                for side in ready_sides
            ):
                report("Сбор сундуков приостановлен · Tappo не подтвердил открытие после 5 попыток")
            elif not ready_sides:
                if isinstance(balance, int) and not isinstance(balance, bool) and balance < CHEST_CLICK_COST:
                    if self.active_mode == MODE_FARM_ONLY:
                        report("Автофарм ждёт баланс 1 000 · автокликер выключен")
                    else:
                        report("Фарм кликов работает · коплю 1 000 для следующего сундука")
                elif self.active_mode == MODE_FARM_ONLY:
                    report("Автофарм работает · ожидаю готовности сундуков · курсор свободен")
                else:
                    report("Автофарм и автокликер работают · ожидаю готовности сундуков")

            self.stop_event.wait(AFK_POLL_SECONDS)

        report("Автосбор сундуков остановлен", log_event=True)

    @staticmethod
    def _side_title(side: str) -> str:
        return "нижний сундук" if side == "lower" else "верхний сундук"

    def _click_worker(self, target: Optional[tuple[int, int]], interval_ms: int,
                      cdp_port: Optional[int]) -> None:
        """Run the autoclicker while the chest collector runs in its own thread.

        When a screen point is configured, ordinary Windows clicks are tried first.
        The CDP pet click is an automatic backup if Tappo's cumulative click counter
        does not advance. With no configured point, CDP is used from the start.
        """
        interval_s = interval_ms / 1000.0
        next_click = time.perf_counter() + 0.6
        next_process_check = 0.0
        next_cdp_retry = 0.0
        tappo_running = False
        count = 0
        session = None
        current_port = cdp_port
        backend = "screen" if target is not None else "cdp"
        physical_attempts = 0
        baseline_clicks = None
        verify_started = time.perf_counter()
        initial_state = self.cdp_state if isinstance(self.cdp_state, dict) else {}
        initial_clicks = initial_state.get("current_clicks")
        if isinstance(initial_clicks, int) and not isinstance(initial_clicks, bool):
            baseline_clicks = initial_clicks
        try:
            if IS_WINDOWS:
                kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
            while not self.stop_event.is_set():
                now = time.perf_counter()
                if now >= next_process_check:
                    tappo_running = is_tappo_running()
                    next_process_check = now + 1.0
                    if not tappo_running:
                        status = "Пауза · оригинальный Wuwa Tappo не запущен"
                    elif backend == "screen":
                        status = "Автокликер работает · проверяю, засчитывает ли Tappo физические клики"
                    else:
                        status = "Автокликер работает через CDP · положение чибика обновляется автоматически"
                    try:
                        self.root.after(0, self._set_click_status, status)
                    except tk.TclError:
                        break
                if not tappo_running:
                    if session is not None:
                        session.close()
                        session = None
                    next_click = time.perf_counter() + interval_s
                    if self.stop_event.wait(0.2):
                        break
                    continue

                delay = next_click - time.perf_counter()
                if delay > 0 and self.stop_event.wait(delay):
                    break
                if self.stop_event.is_set():
                    break
                if not is_tappo_running():
                    next_process_check = 0.0
                    continue

                screen_click_sent = False
                if backend == "screen":
                    try:
                        if target is None:
                            raise RuntimeError("Резервная экранная точка не выбрана.")
                        if not user32.SetCursorPos(target[0], target[1]):
                            raise ctypes.WinError(ctypes.get_last_error())
                        send_left_click()
                        screen_click_sent = True
                        physical_attempts += 1
                    except Exception as exc:
                        backend = "cdp"
                        verify_started = time.perf_counter()
                        self.root.after(0, self._set_click_status,
                                        "Физический клик недоступен · перехожу на CDP: " + str(exc)[:75])

                    if backend == "screen":
                        current_state = self.cdp_state if isinstance(self.cdp_state, dict) else {}
                        current_clicks = current_state.get("current_clicks")
                        if (isinstance(current_clicks, int) and not isinstance(current_clicks, bool)
                                and baseline_clicks is None):
                            # CDP may be connected after a physical-only clicker
                            # has already started. Establish a fresh baseline now.
                            baseline_clicks = current_clicks
                            physical_attempts = 0
                            verify_started = time.perf_counter()
                        elapsed = time.perf_counter() - verify_started
                        if should_fallback_to_cdp(
                            True, physical_attempts, baseline_clicks, current_clicks, elapsed
                        ):
                            backend = "cdp"
                            self.root.after(0, self._set_click_status,
                                            "Tappo не засчитал физические клики · автоматически включаю CDP")
                        elif elapsed >= PHYSICAL_CLICK_VERIFY_SECONDS and physical_attempts >= PHYSICAL_CLICK_MIN_ATTEMPTS:
                            if isinstance(current_clicks, int) and not isinstance(current_clicks, bool):
                                if baseline_clicks is None or current_clicks > baseline_clicks:
                                    baseline_clicks = current_clicks
                                    physical_attempts = 0
                                    verify_started = time.perf_counter()
                
                if backend == "cdp" and not screen_click_sent:
                    if session is None:
                        if time.perf_counter() < next_cdp_retry:
                            if self.stop_event.wait(0.2):
                                break
                            continue
                        try:
                            found_port, state, error = tappo_cdp.find_tappo_state(self.launch_cdp_port, timeout=8.0)
                            if state is None or not state.get("logged_in") or found_port is None:
                                raise tappo_cdp.CDPError(error or "Tappo ещё не готов к CDP-кликам")
                            current_port = found_port
                            session = tappo_cdp.TappoSession(current_port, timeout=5.0)
                            session.connect()
                            self.root.after(0, self._set_click_status,
                                            "Автокликер перешёл на CDP · курсор не перемещается · чибик отслеживается")
                        except Exception as exc:
                            write_launch_log("Ошибка подключения CDP-резерва: " + str(exc))
                            if session is not None:
                                session.close()
                                session = None
                            next_cdp_retry = time.perf_counter() + 2.0
                            self.root.after(0, self._set_click_status,
                                            "CDP-резерв ждёт восстановления связи · " + str(exc)[:85])
                            next_click = time.perf_counter() + interval_s
                            continue
                    try:
                        click_result = session.click_pet()
                        if count == 0 or count % 20 == 0:
                            self.root.after(0, self._set_click_status,
                                            "Автокликер через CDP · " + str(click_result.get("selector", ".pet-dock")))
                    except Exception as exc:
                        write_launch_log("Ошибка CDP-клика: " + str(exc))
                        try:
                            session.close()
                        except Exception:
                            pass
                        session = None
                        next_cdp_retry = time.perf_counter() + 2.0
                        self.root.after(0, self._set_click_status,
                                        "CDP-клик не прошёл · переподключаюсь: " + str(exc)[:85])
                        next_click = time.perf_counter() + interval_s
                        continue

                count += 1
                try:
                    self.root.after(0, self._update_session_count, count)
                except tk.TclError:
                    break
                next_click += interval_s
                now = time.perf_counter()
                if next_click < now - interval_s:
                    next_click = now + interval_s
        except Exception as exc:
            try:
                self.root.after(0, self._worker_error, str(exc))
            except tk.TclError:
                pass
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass
            if IS_WINDOWS:
                kernel32.SetThreadExecutionState(ES_CONTINUOUS)

    def _set_click_status(self, message: str) -> None:
        if not self.closing:
            self.status_var.set(message)

    def _update_session_count(self, count: int) -> None:
        if not self.closing:
            self.click_count = count
            self.session_count_var.set(f"Отправлено Companion: {count:,}".replace(",", " "))

    def _worker_error(self, details: str) -> None:
        if not self.closing:
            write_launch_log("Ошибка AFK-фарма: " + str(details))
            self.stop(show_message=False)
            self.dialogs.showerror("Ошибка AFK-фарма", details, parent=self.root)

    def _hotkey_worker(self, modifiers: int, virtual_key: int) -> None:
        self.hotkey_thread_id = int(kernel32.GetCurrentThreadId())
        msg = MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        registered = bool(user32.RegisterHotKey(None, HOTKEY_ID, modifiers, virtual_key))
        self.hotkey_registered = registered
        self.hotkey_ready.set()
        if not registered:
            return
        try:
            while True:
                result = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    try:
                        self.root.after(0, self.stop)
                    except tk.TclError:
                        break
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)

    def stop(self, show_message: bool = True) -> None:
        self.stop_event.set()
        if self.hotkey_thread_id is not None and IS_WINDOWS:
            user32.PostThreadMessageW(self.hotkey_thread_id, WM_QUIT, 0, 0)
            self.hotkey_thread_id = None
        if self.hotkey_thread is not None and self.hotkey_thread.is_alive():
            self.hotkey_thread.join(timeout=0.5)
        self.hotkey_registered = False
        if not self.running:
            return
        self.running = False
        self.status_var.set("Работа Companion остановлена")
        self.chest_auto_status_var.set(
            "Автосбор сундуков остановлен" if self.active_mode != MODE_CLICKER_ONLY
            else "Автосбор отключён в последнем режиме"
        )
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self._update_target_controls()
        self._on_mode_change()
        self.hotkey_var.set(f"{self.hotkey_display_var.get()} — глобальная остановка Companion")
        if not self.closing:
            self.root.deiconify()
            self.root.lift()

    def close(self) -> None:
        self.closing = True
        self.stop_event.set()
        self.cdp_stop.set()
        if self.hotkey_thread_id is not None and IS_WINDOWS:
            user32.PostThreadMessageW(self.hotkey_thread_id, WM_QUIT, 0, 0)
            self.hotkey_thread_id = None
        unload_private_fonts(getattr(self, "private_font_paths", []))
        # Once this run is about to end, its current folder becomes an archive.
        # Keep nine older archives so the just-finished session brings the total
        # back to the configured maximum of ten. The current folder is excluded.
        prune_archived_log_sessions(
            current_session_id=_LOG_SESSION_ID,
            max_archived=MAX_ARCHIVED_LOG_SESSIONS - 1,
        )
        self.root.destroy()


def main() -> None:
    if sys.argv[1:2] == ["--apply-exe-update"]:
        if len(sys.argv) != 9:
            raise SystemExit(2)
        result = run_exe_update_helper(
            Path(sys.argv[2]),
            Path(sys.argv[3]),
            int(sys.argv[4]),
            sys.argv[5],
            Path(sys.argv[6]),
            Path(sys.argv[7]),
            sys.argv[8],
        )
        raise SystemExit(result)

    cleanup_stale_exe_update_helpers()
    cleanup_stale_source_update_bootstraps()
    if "--autostart-launch" in sys.argv[1:]:
        write_autostart_log(f"COMPANION STARTED; PID={os.getpid()}; VERSION={VERSION}")
    startup_marker_path = None
    try:
        marker_index = sys.argv.index("--exe-update-started")
        if marker_index + 1 < len(sys.argv):
            startup_marker_path = Path(sys.argv[marker_index + 1])
    except ValueError:
        pass
    root = tk.Tk()
    configure_app_window_icon(root)
    CompanionApp(root)
    if startup_marker_path is not None:
        # Tk executes this callback only after mainloop starts; a live process alone is not enough.
        root.after(250, write_exe_update_startup_marker, startup_marker_path)
    root.mainloop()


if __name__ == "__main__":
    main()
