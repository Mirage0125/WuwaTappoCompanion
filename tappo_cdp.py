# -*- coding: utf-8 -*-
"""Local WebView2/CDP monitor and input controller for Wuwa Tappo.

Only connects to the loopback debugging endpoint assigned to this Companion
launch. Reads DOM / Pinia state; a small account-scoped in-memory observer records
successful native chest openings so hidden countdowns can still be displayed.
Explicit AFK actions may dispatch pet input or click a validated native reward
button. No game API or credentials are accessed.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import socket
import struct
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

# This expression reads public DOM / Pinia state and installs a passive,
# in-memory observer for native chest clicks. It never triggers a game action,
# changes Tappo files, sends HTTP requests, or moves the system cursor.
STATE_JS = r"""
(function () {
  try {
    var root = document.querySelector('#app');
    var vue = root && root.__vue_app__;
    var pinia = vue && vue.config && vue.config.globalProperties.$pinia;
    var store = pinia && pinia._s && pinia._s.get('GlobalState');
    if (!store) return JSON.stringify({ok:false, reason:'no-store'});

    var state = store.$state || {};
    var user = state.userInfo || {};
    var loggedIn = !!store.isLoggedIn;

    // Tappo's account display name is stored in GlobalState.userInfo. Field
    // spelling has differed between builds, so accept the common variants,
    // but never substitute an account ID or an environment name.
    function readNickname(source) {
      if (!source || typeof source !== 'object') return '';
      var keys = [
        'nickname', 'nickName', 'nick_name', 'userNickname', 'user_nickname',
        'displayName', 'display_name', 'userName', 'user_name', 'username', 'name'
      ];
      for (var i = 0; i < keys.length; i++) {
        var value = source[keys[i]];
        if (typeof value === 'string') {
          value = value.replace(/\s+/g, ' ').trim();
          if (value) return value.slice(0, 64);
        }
      }
      return '';
    }
    var nickname = readNickname(user) || readNickname(state) || readNickname(store);

    var balance = Number.isSafeInteger(store.totalClickCount) && store.totalClickCount >= 0
      ? store.totalClickCount : null;
    if (balance === null) {
      var nodes = document.querySelectorAll('.text.web-bold-font');
      for (var i = 0; i < nodes.length; i++) {
        var value = String(nodes[i].textContent || '').trim();
        if (/^\d+$/.test(value)) {
          var parsed = Number(value);
          if (Number.isSafeInteger(parsed)) { balance = parsed; break; }
        }
      }
    }

    // Tappo 1.0.2+ may keep the active cooldown inside the pet component and
    // omit the chest DOM until hover. Profile fields provide the initial expiry;
    // a passive Pinia action observer keeps a newer local expiry after a native
    // chest click, because profile timestamps can lag behind a successful open.
    var CHEST_COOLDOWN_MS = 30 * 60 * 1000;
    var CHEST_HINT_MAX_AGE_MS = 24 * 60 * 60 * 1000;
    var chestMonitorKey = '__WUWA_TAPPO_COMPANION_CHEST_MONITOR__';
    var account = loggedIn && user.cuid ? String(user.cuid) : null;

    function installChestMonitor() {
      var oldMonitor = window[chestMonitorKey];
      if (oldMonitor && oldMonitor.store === store && oldMonitor.account === account) {
        if (oldMonitor.pending && Date.now() - oldMonitor.pending.at > 60000) {
          oldMonitor.pending = null;
        }
        return oldMonitor;
      }
      // Preserve a locally confirmed cooldown when Vue replaces the Pinia store
      // but the signed-in account is still the same. Never carry it across users.
      var inheritedReadyAt = oldMonitor && oldMonitor.account === account
        ? oldMonitor.readyAt : null;
      if (oldMonitor) {
        try {
          if (typeof oldMonitor.stopAction === 'function') oldMonitor.stopAction();
        } catch (e) {}
        try {
          if (oldMonitor.clickHandler && document.removeEventListener)
            document.removeEventListener('click', oldMonitor.clickHandler, true);
        } catch (e) {}
      }

      var monitor = {
        store: store,
        account: account,
        readyAt: inheritedReadyAt || {left: 0, right: 0},
        pending: null,
        stopAction: null,
        clickHandler: null
      };

      if (account && document.addEventListener) {
        monitor.clickHandler = function (event) {
          try {
            var target = event && event.target;
            if (target && target.nodeType === 3) target = target.parentElement;
            var button = target && typeof target.closest === 'function'
              ? target.closest('.reward-btn') : null;
            if (!button || button.disabled || !store.isLoggedIn) return;
            var slot = button.closest('.reward-anchor--left') ? 'left'
              : button.closest('.reward-anchor--right') ? 'right' : null;
            if (slot) monitor.pending = {slot: slot, at: Date.now(), account: account};
          } catch (e) {
            // A changed DOM must not interfere with the original Tappo click.
          }
        };
        document.addEventListener('click', monitor.clickHandler, true);
      }

      if (account && typeof store.$onAction === 'function') {
        try {
          monitor.stopAction = store.$onAction(function (action) {
            if (!action || action.name !== 'applyChestClickConsume' || !monitor.pending ||
                !Array.isArray(action.args) || !(Number(action.args[0]) > 0) ||
                typeof action.after !== 'function') return;
            var pending = monitor.pending;
            action.after(function () {
              try {
                if (window[chestMonitorKey] !== monitor || monitor.pending !== pending) return;
                var currentUser = (store.$state || {}).userInfo || {};
                if (!store.isLoggedIn || String(currentUser.cuid || '') !== pending.account ||
                    Date.now() - pending.at > 60000) return;
                monitor.readyAt[pending.slot] = Date.now() + CHEST_COOLDOWN_MS;
                monitor.pending = null;
              } catch (e) {
                // Monitoring is best-effort; the native application owns the action.
              }
            });
          }, true);
        } catch (e) {
          monitor.stopAction = null;
        }
      }
      window[chestMonitorKey] = monitor;
      return monitor;
    }

    var chestMonitor = installChestMonitor();
    var snapshotNow = Date.now();

    function timestampMs(value) {
      var parsed = Number(value);
      return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
    }

    function hiddenChestHint(side) {
      if (!loggedIn) return {state:'hidden', remaining_ms:null, label:''};
      var profileReadyAt = timestampMs(user[side + '_treasure_chest']);
      var cachedReadyAt = timestampMs(chestMonitor.readyAt[side]);
      var readyAt = Math.max(profileReadyAt, cachedReadyAt);
      if (!readyAt || snapshotNow - readyAt > CHEST_HINT_MAX_AGE_MS ||
          readyAt - snapshotNow > CHEST_HINT_MAX_AGE_MS) {
        return {state:'hidden', remaining_ms:null, label:''};
      }
      if (readyAt > snapshotNow) {
        return {state:'profile-countdown', remaining_ms:readyAt - snapshotNow,
          ready_at_ms:readyAt, label:''};
      }
      // A passed profile expiry is only a display hint. It never authorizes
      // the collector to click: that still requires Tappo's live native button.
      return {state:'profile-ready-hint', remaining_ms:0,
        ready_at_ms:readyAt, label:'Готово · проверь Tappo'};
    }

    function chest(side) {
      var anchor = document.querySelector('.reward-anchor--' + side);
      if (!anchor) return hiddenChestHint(side);
      // Read the countdown before checking the button: during cooldown the
      // button can exist and be disabled at the same time as the timer.
      var cd = anchor.querySelector('.reward-countdown__text');
      var label = cd ? String(cd.textContent || '').trim() : '';
      var match = /^(\d{1,3}):([0-5]\d)$/.exec(label);
      var seconds = match ? Number(match[1]) * 60 + Number(match[2]) : null;
      if (match && seconds > 0) {
        return {state:'countdown', remaining_ms:seconds * 1000, label:label};
      }
      var button = anchor.querySelector('.reward-btn');
      if (button && !button.disabled) {
        chestMonitor.readyAt[side] = 0;
        return {state:'ready', remaining_ms:0, label:'Готов'};
      }
      if (match) {
        return {state:'waiting-button', remaining_ms:0, label:label};
      }
      if (button && button.disabled) {
        var profileHint = hiddenChestHint(side);
        if (profileHint.state !== 'hidden') return profileHint;
        return {state:'disabled', remaining_ms:null, label:'Кнопка заблокирована'};
      }
      return hiddenChestHint(side);
    }

    return JSON.stringify({
      ok:true,
      now:snapshotNow,
      logged_in:loggedIn,
      nickname:nickname,
      balance:balance,
      current_clicks:(Number.isSafeInteger(store.cumulativeClickCount) && store.cumulativeClickCount >= 0)
        ? store.cumulativeClickCount : null,
      synced_clicks:(Number.isSafeInteger(user.total_click_count) && user.total_click_count >= 0)
        ? user.total_click_count : null,
      consumed_clicks:(Number.isSafeInteger(user.total_click_consume) && user.total_click_consume >= 0)
        ? user.total_click_consume : null,
      lower_chest:chest('left'),
      upper_chest:chest('right')
    });
  } catch (e) {
    return JSON.stringify({ok:false, reason:'read-error', error:String(e).slice(0,180)});
  }
})()
"""


# The selector is used by WuwaTappoPlus to follow the user's own desktop pet.
# The rectangle is read on every click, so movement and scaling are handled live.
PET_TARGET_JS = r"""
(function () {
  try {
    /* WUWA_TAPPO_COMPANION_PET_TARGET */
    var pet = document.querySelector('.pet-dock .cat-wrap');
    var selector = '.pet-dock .cat-wrap';
    var rect = pet && pet.isConnected ? pet.getBoundingClientRect() : null;
    if (!rect || rect.width < 2 || rect.height < 2) {
      pet = document.querySelector('.pet-dock');
      selector = '.pet-dock';
      rect = pet && pet.isConnected ? pet.getBoundingClientRect() : null;
    }
    if (!pet || !pet.isConnected) return JSON.stringify({ok:false, reason:'pet-not-found'});
    if (!rect || rect.width < 2 || rect.height < 2)
      return JSON.stringify({ok:false, reason:'pet-not-laid-out'});
    var x = rect.left + rect.width / 2;
    var y = rect.top + rect.height / 2;
    if (!Number.isFinite(x) || !Number.isFinite(y) ||
        x < 0 || y < 0 || x >= window.innerWidth || y >= window.innerHeight)
      return JSON.stringify({ok:false, reason:'pet-outside-viewport'});
    return JSON.stringify({ok:true, selector:selector, x:x, y:y,
      width:rect.width, height:rect.height,
      viewport_width:window.innerWidth, viewport_height:window.innerHeight});
  } catch (e) {
    return JSON.stringify({ok:false, reason:'pet-read-error', error:String(e).slice(0,160)});
  }
})()
"""

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(
    urllib.request.ProxyHandler({}),
    _NoRedirect(),
)


class CDPError(RuntimeError):
    pass


def _get_json(url: str, timeout: float = 1.8):
    try:
        with _OPENER.open(url, timeout=timeout) as response:
            return json.load(response)
    except Exception as exc:
        raise CDPError(str(exc)) from exc


def _cdp_type_tokens(value: object) -> set[str]:
    """Normalize CDP target type values across WebView2 serializer variants.

    Chromium normally returns the scalar string ``"page"``. Some embedded
    WebView2/Tauri builds have exposed the same value as an array or as a
    whitespace-delimited diagnostic string. Treat those equivalent forms the
    same, without accepting unrelated target types such as ``browser``.
    """
    tokens: set[str] = set()
    if isinstance(value, str):
        tokens.update(part.casefold() for part in re.split(r"[\s,;]+", value.strip()) if part)
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            tokens.update(_cdp_type_tokens(item))
    return tokens


def _page_rank(target: dict) -> int:
    """Prioritize Tauri's usual origin but allow version-specific WebView origins.

    The URL is not the trust boundary: TappoSession additionally requires a
    loopback WebSocket on the exact launch-assigned port and verifies the
    Vue/Pinia state signature inside the page before using it.
    """
    if not isinstance(target, dict):
        return -1
    type_tokens = _cdp_type_tokens(target.get("type"))
    url = str(target.get("url") or "")
    if not url:
        return 0 if "page" in type_tokens else -1
    try:
        parsed = urlparse(url)
    except ValueError:
        return 0 if "page" in type_tokens else -1
    if parsed.username is not None or parsed.password is not None:
        return -1
    is_tauri_origin = parsed.scheme in {"http", "https"} and parsed.hostname == "tauri.localhost"
    # Some affected WebView2 builds omit the `type` field for their main page.
    # Allow the exact Tauri origin only when type metadata is absent or says
    # `page`; an explicit non-page type (for example `browser`) is rejected.
    # The caller still requires the assigned-port loopback WebSocket and
    # validates the live Vue/Pinia store before accepting this target as Tappo.
    if type_tokens and "page" not in type_tokens:
        return -1
    if "page" not in type_tokens and not is_tauri_origin:
        return -1
    if is_tauri_origin:
        if url.rstrip("/").endswith("#") or url.endswith("#/"):
            return 100
        return 90
    # Some Tappo/WebView2 releases expose a different local or custom origin.
    # Such page targets are candidates only; they are not trusted until the
    # assigned-port WebSocket and the in-page Tappo signature both validate.
    return 10


def list_tappo_targets(port: int, timeout: float = 1.8) -> list[dict]:
    data = _get_json(f"http://127.0.0.1:{int(port)}/json/list", timeout=timeout)
    if isinstance(data, dict):
        # A few embedded CDP endpoints wrap the normal list in an object.
        for key in ("targetInfos", "targets", "result"):
            candidate = data.get(key)
            if isinstance(candidate, list):
                data = candidate
                break
        else:
            if "type" in data:
                data = [data]
    if not isinstance(data, list):
        raise CDPError("Неверный ответ CDP")
    pages = [item for item in data if isinstance(item, dict) and _page_rank(item) >= 0]
    pages.sort(key=_page_rank, reverse=True)
    return pages


class _WebSocket:
    """Minimal RFC 6455 client sufficient for one local CDP target."""

    def __init__(self, url: str, timeout: float = 2.0):
        parsed = urlparse(url)
        if parsed.scheme != "ws" or parsed.hostname not in ("127.0.0.1", "localhost"):
            raise CDPError("CDP endpoint must be a local ws:// address")
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(timeout)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        response = bytearray()
        while b"\r\n\r\n" not in response:
            chunk = self.sock.recv(4096)
            if not chunk:
                self.close()
                raise CDPError("CDP WebSocket закрыт во время handshake")
            response.extend(chunk)
            if len(response) > 65536:
                self.close()
                raise CDPError("Слишком длинный WebSocket handshake")
        head = bytes(response).split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
        if " 101 " not in head:
            self.close()
            raise CDPError("CDP отказал в WebSocket handshake")
        expected = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
        ).digest()).decode("ascii")
        if ("Sec-WebSocket-Accept: " + expected).lower() not in head.lower():
            self.close()
            raise CDPError("Некорректный WebSocket accept")

    @staticmethod
    def _encode_client_text_frame(value: str) -> bytes:
        payload = value.encode("utf-8")
        size = len(payload)
        header = bytearray([0x81])
        if size < 126:
            header.append(0x80 | size)
        elif size <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack(">H", size))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack(">Q", size))
        mask = os.urandom(4)
        header.extend(mask)
        masked_payload = bytes(byte ^ mask[i & 3] for i, byte in enumerate(payload))
        return bytes(header) + masked_payload

    def send_text_many(self, values: list[str]) -> None:
        """Write several ordered CDP text frames in one socket operation."""
        if not values:
            return
        frames = [self._encode_client_text_frame(value) for value in values]
        self.sock.sendall(b"".join(frames))

    def send_text(self, value: str) -> None:
        self.send_text_many([value])

    def _recv_exact(self, size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            chunk = self.sock.recv(size - len(chunks))
            if not chunk:
                raise CDPError("CDP WebSocket отключился")
            chunks.extend(chunk)
        return bytes(chunks)

    def recv_text(self) -> str:
        parts = []
        while True:
            first, second = self._recv_exact(2)
            final = bool(first & 0x80)
            opcode = first & 0x0F
            masked = bool(second & 0x80)
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self._recv_exact(2))[0]
            elif size == 127:
                size = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            payload = self._recv_exact(size) if size else b""
            if mask:
                payload = bytes(byte ^ mask[i & 3] for i, byte in enumerate(payload))
            if opcode == 0x8:
                raise CDPError("CDP WebSocket закрыл соединение")
            if opcode == 0x9:  # ping
                self._send_control(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x0):
                parts.append(payload)
                if final:
                    return b"".join(parts).decode("utf-8", "replace")

    def _send_control(self, opcode: int, payload: bytes) -> None:
        mask = os.urandom(4)
        size = len(payload)
        header = bytearray([0x80 | opcode, 0x80 | size])
        header.extend(mask)
        header.extend(byte ^ mask[i & 3] for i, byte in enumerate(payload))
        self.sock.sendall(header)

    def close(self) -> None:
        sock = getattr(self, "sock", None)
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
            self.sock = None


def chest_click_expression(side: str, minimum_balance: int = 1000) -> str:
    """Build a narrowly scoped expression for one native Tappo chest button."""
    if side not in {"left", "right"}:
        raise ValueError("side must be 'left' or 'right'")
    if (not isinstance(minimum_balance, int) or isinstance(minimum_balance, bool)
            or minimum_balance < 1 or minimum_balance > 1_000_000):
        raise ValueError("minimum_balance must be an integer from 1 to 1,000,000")
    side_json = json.dumps(side)
    return r"""(function () {
      try {
        /* WUWA_TAPPO_COMPANION_NATIVE_CHEST_CLICK */
        var side = SIDE_VALUE;
        var minimumBalance = MINIMUM_BALANCE;
        var root = document.querySelector('#app');
        var vue = root && root.__vue_app__;
        var pinia = vue && vue.config && vue.config.globalProperties.$pinia;
        var store = pinia && pinia._s && pinia._s.get('GlobalState');
        if (!store || !store.isLoggedIn) return JSON.stringify({status:'not_logged_in'});

        var balance = Number.isSafeInteger(store.totalClickCount) && store.totalClickCount >= 0
          ? store.totalClickCount : null;
        if (balance === null) {
          var nodes = document.querySelectorAll('.text.web-bold-font');
          for (var i = 0; i < nodes.length; i++) {
            var value = String(nodes[i].textContent || '').trim();
            if (/^\d+$/.test(value)) {
              var parsed = Number(value);
              if (Number.isSafeInteger(parsed)) { balance = parsed; break; }
            }
          }
        }
        if (balance === null) return JSON.stringify({status:'no_balance'});
        if (balance < minimumBalance)
          return JSON.stringify({status:'low_balance', balance:balance, required:minimumBalance});

        var anchor = document.querySelector('.reward-anchor--' + side);
        if (!anchor || !anchor.isConnected) return JSON.stringify({status:'hidden'});
        var countdown = anchor.querySelector('.reward-countdown__text');
        var label = countdown ? String(countdown.textContent || '').trim() : '';
        var match = /^(\d{1,3}):([0-5]\d)$/.exec(label);
        if (match && (Number(match[1]) * 60 + Number(match[2])) > 0)
          return JSON.stringify({status:'cooldown', label:label});

        var button = anchor.querySelector('.reward-btn');
        if (!button) return JSON.stringify({status:'no_button'});
        if (button.disabled) return JSON.stringify({status:'disabled'});
        // Do not gate on visual presentation. Tappo is a desktop overlay and
        // users may change its opacity, scale, or visibility settings. A DOM
        // click does not require the button to occupy visible screen pixels.
        var buttonLabel = String(button.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40);
        button.click();
        return JSON.stringify({status:'clicked', side:side, balance_before:balance, label:buttonLabel});
      } catch (e) {
        return JSON.stringify({status:'page_error', error:String(e).slice(0,180)});
      }
    })()""".replace("SIDE_VALUE", side_json).replace("MINIMUM_BALANCE", str(minimum_balance))




def format_chest_collection_status(
    side: str,
    phase: str,
    *,
    attempt: int = 0,
    maximum: int = 5,
    detail: Optional[str] = None,
) -> str:
    """Format one explicit stage of the native chest-collection lifecycle."""
    if side not in {"lower", "upper"}:
        raise ValueError("side must be 'lower' or 'upper'")
    if (not isinstance(attempt, int) or isinstance(attempt, bool)
            or not isinstance(maximum, int) or isinstance(maximum, bool)
            or maximum < 1):
        raise ValueError("attempt and maximum must be valid integers")

    title = "нижний сундук" if side == "lower" else "верхний сундук"
    clean_detail = " ".join(str(detail or "").split())[:120]
    stages = {
        "detected": f"Обнаружен {title}",
        "waiting": f"{title.capitalize()} · ожидание готовности",
        "timer_elapsed": f"{title.capitalize()} · таймер завершён, ожидаю штатную кнопку Tappo",
        "ready": f"{title.capitalize()} готов · подтверждаю готовность",
        "attempt": f"Попытка сбора: {title} · {attempt}/{maximum}",
        "confirming": f"{title.capitalize()} · нажатие отправлено, ожидаю подтверждения Tappo",
        "success": f"{title.capitalize()} открыт · Tappo подтвердил сбор",
        "retry": f"{title.capitalize()} не подтверждён · повторная попытка {attempt}/{maximum}",
        "paused": f"Сбор {title} приостановлен после {maximum} неудачных попыток",
    }
    if phase == "error":
        message = f"Ошибка сбора: {title}"
        if clean_detail:
            message += " · " + clean_detail
        return f"{message} · попытка {attempt}/{maximum}"
    if phase not in stages:
        raise ValueError(f"Unknown chest collection phase: {phase}")
    message = stages[phase]
    if phase == "success" and clean_detail:
        message += " · " + clean_detail
    elif phase == "retry" and clean_detail:
        message += " · " + clean_detail
    return message


def chest_open_confirmation(
    chest_state: object,
    consumed_before: object,
    consumed_now: object,
    minimum_balance: int = 1000,
) -> Optional[str]:
    """Return evidence that Tappo accepted a chest opening, never mere dispatch."""
    if not isinstance(chest_state, str) or chest_state not in {
        "ready", "countdown", "waiting-button", "profile-countdown"
    }:
        return None
    if chest_state in {"countdown", "waiting-button", "profile-countdown"}:
        return "таймер сундука обновлён"
    valid_before = (
        isinstance(consumed_before, int) and not isinstance(consumed_before, bool)
        and consumed_before >= 0
    )
    valid_now = (
        isinstance(consumed_now, int) and not isinstance(consumed_now, bool)
        and consumed_now >= 0
    )
    if (
        valid_before and valid_now
        and isinstance(minimum_balance, int) and not isinstance(minimum_balance, bool)
        and minimum_balance > 0
        and consumed_now >= consumed_before + minimum_balance
    ):
        return "Tappo подтвердил расход кликов"
    return None


class TappoSession:
    def __init__(self, port: int, timeout: float = 2.0):
        self.port = int(port)
        self.timeout = timeout
        self.ws: Optional[_WebSocket] = None
        self.seq = 0

    def connect(self) -> None:
        self.close()
        targets = list_tappo_targets(self.port, timeout=self.timeout)
        if not targets:
            raise CDPError("На этом порту не найдено окно оригинального Wuwa Tappo")
        last_error = None
        for target in targets:
            try:
                ws_url = str(target.get("webSocketDebuggerUrl") or "")
                ws_parsed = urlparse(ws_url)
                if (ws_parsed.scheme != "ws" or ws_parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                        or ws_parsed.port != self.port):
                    last_error = "WebSocket-адрес не совпадает с локальным портом запуска Tappo"
                    continue
                ws = _WebSocket(ws_url, self.timeout)
                self.ws = ws
                verdict = self.evaluate("(function(){var a=document.querySelector('#app');return !!(a&&a.__vue_app__&&a.__vue_app__.config.globalProperties.$pinia&&a.__vue_app__.config.globalProperties.$pinia._s.get('GlobalState'));})()")
                if verdict is True:
                    return
                last_error = "страница не похожа на Tappo"
            except Exception as exc:
                last_error = str(exc)
            self.close()
        raise CDPError(last_error or "Не удалось подключиться к окну Tappo")

    def command(self, method: str, params: Optional[dict] = None) -> dict:
        """Send one CDP command and return its result object."""
        if self.ws is None:
            self.connect()
        self.seq += 1
        command_id = self.seq
        assert self.ws is not None
        self.ws.send_text(json.dumps({
            "id": command_id,
            "method": method,
            "params": params or {},
        }))
        while True:
            message = json.loads(self.ws.recv_text())
            if message.get("id") != command_id:
                continue
            if message.get("error"):
                error = message["error"]
                raise CDPError(str(error.get("message") or "Ошибка команды CDP")[:180])
            return message.get("result") or {}

    def command_batch(self, commands: list[tuple[str, Optional[dict]]]) -> list[dict]:
        """Pipeline ordered CDP commands in one socket write and collect every response."""
        if not commands:
            return []
        if self.ws is None:
            self.connect()

        command_ids = []
        payloads = []
        for method, params in commands:
            self.seq += 1
            command_id = self.seq
            command_ids.append(command_id)
            payloads.append(json.dumps({
                "id": command_id,
                "method": method,
                "params": params or {},
            }))

        assert self.ws is not None
        self.ws.send_text_many(payloads)

        pending = set(command_ids)
        responses = {}
        first_error = None
        while pending:
            message = json.loads(self.ws.recv_text())
            if not isinstance(message, dict):
                continue
            response_id = message.get("id")
            if response_id not in pending:
                # Ignore CDP events and responses to unrelated commands.
                continue
            pending.remove(response_id)
            if message.get("error"):
                error = message["error"]
                detail = error.get("message") if isinstance(error, dict) else None
                if first_error is None:
                    first_error = CDPError(str(detail or "Ошибка команды CDP")[:180])
            else:
                result = message.get("result") or {}
                responses[response_id] = result if isinstance(result, dict) else {}

        if first_error is not None:
            raise first_error
        return [responses.get(command_id, {}) for command_id in command_ids]

    def evaluate(self, expression: str):
        result = self.command("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        })
        if "exceptionDetails" in result:
            raise CDPError("Ошибка выполнения сценария на странице")
        return (result.get("result") or {}).get("value")

    def pet_click_point(self) -> dict:
        """Read the current pet hit point from the live DOM layout."""
        raw = self.evaluate(PET_TARGET_JS)
        if not isinstance(raw, str):
            raise CDPError("Tappo не вернул координаты питомца")
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise CDPError("Не удалось разобрать положение питомца") from exc
        if not isinstance(data, dict) or not data.get("ok"):
            reason = (data or {}).get("reason", "unknown") if isinstance(data, dict) else "bad-response"
            messages = {
                "pet-not-found": "В интерфейсе Tappo не найден питомец (.pet-dock)",
                "pet-not-laid-out": "Питомец сейчас скрыт или не имеет размеров",
                "pet-outside-viewport": "Питомец находится за пределами области WebView2",
            }
            raise CDPError(messages.get(reason, "Не удалось определить область питомца: " + str(reason)))
        x, y = data.get("x"), data.get("y")
        if not isinstance(x, (int, float)) or isinstance(x, bool) or not isinstance(y, (int, float)) or isinstance(y, bool):
            raise CDPError("Tappo вернул некорректные координаты питомца")
        return data

    def click_pet(self) -> dict:
        """Click the pet through Chromium's input pipeline, without moving the OS cursor.

        The pet's bounds are recalculated for every click. CDP coordinates are
        viewport CSS pixels, not desktop coordinates, so moving/resizing the
        overlay does not require a new user-selected point.
        """
        point = self.pet_click_point()
        x, y = float(point["x"]), float(point["y"])
        common = {"x": x, "y": y, "modifiers": 0, "pointerType": "mouse"}
        # Preserve hover/press/release order while avoiding one round trip per event.
        self.command_batch([
            ("Input.dispatchMouseEvent", {**common, "type": "mouseMoved"}),
            ("Input.dispatchMouseEvent", {
                **common, "type": "mousePressed", "button": "left", "buttons": 1, "clickCount": 1,
            }),
            ("Input.dispatchMouseEvent", {
                **common, "type": "mouseReleased", "button": "left", "buttons": 0, "clickCount": 1,
            }),
        ])
        return {
            "status": "dispatched",
            "selector": point.get("selector", ".pet-dock"),
            "x": x,
            "y": y,
            "width": point.get("width"),
            "height": point.get("height"),
        }

    def read_state(self) -> dict:
        raw = self.evaluate(STATE_JS)
        if not isinstance(raw, str):
            raise CDPError("Tappo вернул пустое состояние")
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise CDPError("Не удалось разобрать состояние Tappo") from exc
        if not data.get("ok"):
            reason = data.get("reason", "неизвестно")
            if reason == "no-store":
                raise CDPError("Окно Tappo ещё загружается или не авторизовано")
            raise CDPError("Tappo пока не отдаёт состояние: " + str(reason))
        return data

    def click_ready_chest(self, side: str, minimum_balance: int = 1000) -> dict:
        """Click one ready native chest button regardless of visual presentation.

        The page rechecks login, balance, countdown, DOM presence and disabled
        state immediately before dispatching the ordinary DOM click event. The
        overlay's opacity, scale, and visibility settings are not click gates.
        The game itself remains responsible for processing and confirming reward.
        """
        expression = chest_click_expression(side, minimum_balance)
        raw = self.evaluate(expression)
        if not isinstance(raw, str):
            raise CDPError("Tappo не вернул результат попытки открытия сундука")
        try:
            result = json.loads(raw)
        except ValueError as exc:
            raise CDPError("Не удалось разобрать результат открытия сундука") from exc
        if not isinstance(result, dict) or not isinstance(result.get("status"), str):
            raise CDPError("Tappo вернул некорректный результат открытия сундука")
        return result

    def close(self) -> None:
        if self.ws is not None:
            self.ws.close()
        self.ws = None


def format_connection_status(
    *,
    process_running: bool,
    managed: bool,
    connected: bool,
    attempts: int = 0,
    error: Optional[str] = None,
    recovered: bool = False,
) -> str:
    """Describe the current Tappo CDP connection without hiding the failure reason."""
    if connected:
        prefix = "Связь восстановлена" if recovered else "Подключено к Tappo"
        return prefix + " · канал Companion активен"
    if not process_running:
        return "Tappo не запущен · ожидание запуска"
    if not managed:
        return "Tappo запущен вне Companion · перезапусти его кнопкой в Companion"

    attempt = max(1, int(attempts))
    reason = "причина не определена"
    if isinstance(error, str) and error.strip():
        reason = " ".join(error.split())[:150]
    if recovered:
        return f"Связь потеряна · повторная попытка {attempt} · {reason}"
    if attempt == 1:
        return f"Подключение к Tappo · попытка {attempt} · {reason}"
    return f"Подключение не установлено · повторная попытка {attempt} · {reason}"


def find_tappo_state(port: Optional[int] = None, timeout: float = 1.6) -> tuple[Optional[int], Optional[dict], Optional[str]]:
    """Connect only to the temporary port assigned to this Companion launch.

    Deliberately do not scan common CDP ports, registry settings, or other
    debugging endpoints on the machine.
    """
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        return None, None, "Запусти Wuwa Tappo кнопкой в Companion для подключения баланса и таймеров."

    session = TappoSession(port, timeout=max(0.5, min(float(timeout), 8.0)))
    try:
        session.connect()
        return port, session.read_state(), None
    except Exception as exc:
        return None, None, "Не удалось подключиться к Tappo на временном порту. " + str(exc)[:140]
    finally:
        session.close()


LEGACY_CDP_REGISTRY_PATH = r"Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
LEGACY_CDP_VALUE_NAME = "WuwaTappo.exe"
_LEGACY_CDP_VALUE_RE = re.compile(r"^--remote-debugging-port=([1-9]\d{0,4})$")


def is_legacy_cdp_argument(value: object) -> bool:
    """Recognize only the exact command-line value written by old Companion builds."""
    if not isinstance(value, str):
        return False
    match = _LEGACY_CDP_VALUE_RE.fullmatch(value.strip())
    return bool(match and 1 <= int(match.group(1)) <= 65535)


def find_legacy_cdp_entries() -> list[dict]:
    """Read the exact legacy WuwaTappo.exe value from HKLM/HKCU; never modify it."""
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []

    hives = (("HKLM", winreg.HKEY_LOCAL_MACHINE), ("HKCU", winreg.HKEY_CURRENT_USER))
    found = []
    for label, hive in hives:
        try:
            with winreg.OpenKey(
                hive, LEGACY_CDP_REGISTRY_PATH, 0,
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
            ) as key:
                value, value_type = winreg.QueryValueEx(key, LEGACY_CDP_VALUE_NAME)
            if value_type == winreg.REG_SZ and is_legacy_cdp_argument(value):
                found.append({"hive": label, "value": value})
        except OSError:
            continue
    return found


def has_legacy_managed_setup() -> bool:
    """Backward-compatible alias: true only while an exact old CDP value exists."""
    return bool(find_legacy_cdp_entries())


def click_ready_chest(port: int, side: str, minimum_balance: int = 1000) -> dict:
    """Connect to a verified Tappo page and click one eligible native chest button."""
    session = TappoSession(port, timeout=2.0)
    try:
        session.connect()
        return session.click_ready_chest(side, minimum_balance)
    finally:
        session.close()


class ChestTimerCache:
    """Keep the last observed chest countdown running when Tappo hides its UI."""

    SIDES = ("lower", "upper")

    def __init__(self, clock=None):
        self._clock = clock or time.monotonic
        self._items: dict[str, Optional[dict]] = {side: None for side in self.SIDES}

    def update(self, state: Optional[dict]) -> None:
        """Refresh cached entries from a successful Tappo state snapshot.

        Hidden snapshots do not erase a previously observed timer. When the
        countdown UI is not mounted, profile expiry or a locally confirmed native
        opening can seed the display without authorizing an automated click.
        """
        if not isinstance(state, dict):
            return
        now = self._clock()
        for side in self.SIDES:
            chest = state.get(f"{side}_chest")
            if not isinstance(chest, dict):
                continue
            status = chest.get("state")
            if status in {"countdown", "profile-countdown"}:
                remaining_ms = chest.get("remaining_ms")
                if (isinstance(remaining_ms, (int, float))
                        and not isinstance(remaining_ms, bool)
                        and math.isfinite(remaining_ms)
                        and remaining_ms >= 0):
                    if remaining_ms <= 0:
                        self._items[side] = {"kind": "estimated_ready"}
                    else:
                        self._items[side] = {
                            "kind": "countdown",
                            "deadline": now + (float(remaining_ms) / 1000.0),
                        }
            elif status == "ready":
                self._items[side] = {"kind": "ready"}
            elif status in {"waiting-button", "profile-ready-hint"}:
                self._items[side] = {"kind": "estimated_ready"}
            elif status == "disabled" and self._items[side] is None:
                self._items[side] = {"kind": "waiting"}
            # "hidden", unknown, or temporarily missing values deliberately
            # preserve the last known deadline instead of resetting the card.

    def has_data(self, side: str) -> bool:
        if side not in self._items:
            raise ValueError(f"Unknown chest side: {side}")
        return self._items[side] is not None

    def format(self, side: str, empty_text: str = "Ожидание обнаружения") -> str:
        if side not in self._items:
            raise ValueError(f"Unknown chest side: {side}")
        item = self._items[side]
        if item is None:
            return empty_text

        kind = item.get("kind")
        if kind == "ready":
            return "Готов к открытию"
        if kind == "estimated_ready":
            return "Готово · проверь Tappo"
        if kind == "waiting":
            return "Ожидание таймера Tappo"
        if kind == "countdown":
            remaining = float(item["deadline"]) - self._clock()
            if remaining <= 0:
                self._items[side] = {"kind": "estimated_ready"}
                return "Готово · проверь Tappo"
            total_seconds = int(math.ceil(remaining))
            minutes, seconds = divmod(total_seconds, 60)
            return f"Осталось {minutes:02d}:{seconds:02d}"
        return empty_text


def format_chest(chest: Optional[dict]) -> str:
    if not isinstance(chest, dict):
        return "Нет данных"
    state = chest.get("state")
    if state == "ready":
        return "Готов к открытию"
    if state == "profile-ready-hint":
        return "Готово · проверь Tappo"
    if state == "profile-countdown":
        ms = chest.get("remaining_ms")
        if isinstance(ms, (int, float)) and ms >= 0:
            total_seconds = int((ms + 999) // 1000)
            minutes, seconds = divmod(total_seconds, 60)
            return f"Осталось {minutes:02d}:{seconds:02d}"
    if state == "disabled":
        return "Ожидание таймера Tappo"
    if state == "waiting-button":
        return "Готово · проверь Tappo"
    if state == "countdown":
        ms = chest.get("remaining_ms")
        if isinstance(ms, (int, float)) and ms >= 0:
            total_seconds = int((ms + 999) // 1000)
            minutes, seconds = divmod(total_seconds, 60)
            return f"Осталось {minutes:02d}:{seconds:02d}"
    return "Ожидание обнаружения"


