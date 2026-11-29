import json
import socket
import socketserver
import struct
import threading
import unittest
from unittest import mock

import tappo_cdp


def _read_exact(stream, size):
    data = b""
    while len(data) < size:
        chunk = stream.recv(size - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


class _FakeCDPHandler(socketserver.BaseRequestHandler):
    def handle(self):
        stream = self.request
        stream.settimeout(2)
        headers = b""
        while b"\r\n\r\n" not in headers:
            headers += stream.recv(4096)
        header_text = headers.decode("latin-1")
        if "Upgrade: websocket" not in header_text:
            body = json.dumps([{
                "type": "page",
                "url": "http://tauri.localhost/#/",
                "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.server.server_address[1]}/devtools/page/test"
            }]).encode()
            stream.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n" +
                           f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
            return

        key = ""
        for line in header_text.split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
        accept = tappo_cdp.base64.b64encode(tappo_cdp.hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
        ).digest()).decode()
        stream.sendall(("HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        self.server.websocket_handshakes += 1

        while True:
            try:
                first, second = _read_exact(stream, 2)
                opcode = first & 0x0F
                length = second & 0x7F
                if length == 126:
                    length = struct.unpack(">H", _read_exact(stream, 2))[0]
                elif length == 127:
                    length = struct.unpack(">Q", _read_exact(stream, 8))[0]
                mask = _read_exact(stream, 4) if second & 0x80 else None
                payload = _read_exact(stream, length) if length else b""
                if mask:
                    payload = bytes(byte ^ mask[i & 3] for i, byte in enumerate(payload))
                if opcode == 8:
                    return
                request = json.loads(payload.decode("utf-8"))
                method = request.get("method")
                params = request.get("params", {})
                self.server.commands.append((method, params))
                expr = params.get("expression", "")
                if method == "Input.dispatchMouseEvent":
                    self.server.events.append((params.get("type"), params.get("x"), params.get("y")))
                    response_obj = {"id": request["id"], "result": {}}
                    response = json.dumps(response_obj).encode("utf-8")
                    if len(response) < 126:
                        frame = bytes([0x81, len(response)]) + response
                    else:
                        frame = bytes([0x81, 126]) + struct.pack(">H", len(response)) + response
                    stream.sendall(frame)
                    continue
                if "WUWA_TAPPO_COMPANION_PET_TARGET" in expr:
                    value = json.dumps({"ok": True, "selector": ".pet-dock .cat-wrap",
                                        "x": 321.5, "y": 123.5, "width": 80, "height": 120})
                    cdp_result = {"type": "string", "value": value}
                elif "WUWA_TAPPO_COMPANION_NATIVE_CHEST_CLICK" in expr:
                    value = json.dumps({"status": "clicked", "side": "right", "balance_before": 1234, "label": "领取"})
                    cdp_result = {"type": "string", "value": value}
                elif "document.querySelector('#app')" in expr and "JSON.stringify" not in expr:
                    value = True
                    cdp_result = {"type": "boolean", "value": value}
                else:
                    state = {
                        "ok": True,
                        "now": 1900000000000,
                        "logged_in": True,
                        "nickname": "MirageUser",
                        "balance": 1234,
                        "current_clicks": 2400,
                        "synced_clicks": 2300,
                        "consumed_clicks": 1066,
                        "lower_chest": {"state": "countdown", "remaining_ms": 65000, "label": "01:05"},
                        "upper_chest": {"state": "ready", "remaining_ms": 0, "label": "Готов"},
                    }
                    cdp_result = {"type": "string", "value": json.dumps(state, ensure_ascii=False)}
                response = json.dumps({"id": request["id"], "result": {"result": cdp_result}}, ensure_ascii=False).encode()
                if len(response) < 126:
                    frame = bytes([0x81, len(response)]) + response
                else:
                    frame = bytes([0x81, 126]) + struct.pack(">H", len(response)) + response
                stream.sendall(frame)
            except (OSError, ValueError, ConnectionError):
                return


class _FakeCDPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self.events = []
        self.commands = []
        self.websocket_handshakes = 0
        super().__init__(*args, **kwargs)


class TappoCDPTests(unittest.TestCase):
    def test_tappo_page_rank_prefers_standard_origin_but_allows_webview_variants(self):
        self.assertEqual(tappo_cdp._page_rank({"type": "page", "url": "http://tauri.localhost/#/"}), 100)
        self.assertEqual(tappo_cdp._page_rank({"type": "page", "url": "https://tauri.localhost/index.html"}), 90)
        self.assertEqual(tappo_cdp._page_rank({"type": "page", "url": "http://127.0.0.1:7000/app"}), 10)
        self.assertEqual(tappo_cdp._page_rank({"type": "page", "url": "tauri://localhost/index.html"}), 10)
        self.assertEqual(tappo_cdp._page_rank({"type": "page", "url": "file:///app/index.html"}), 10)
        self.assertEqual(tappo_cdp._page_rank({"type": "page", "url": "http://user:pass@tauri.localhost/#/"}), -1)
        self.assertEqual(tappo_cdp._page_rank({"type": "browser", "url": "http://tauri.localhost/#/"}), -1)
        self.assertEqual(tappo_cdp._page_rank({"url": "http://tauri.localhost/#/"}), 100)
        self.assertEqual(tappo_cdp._page_rank({"type": "browser", "url": "http://127.0.0.1:7000/app"}), -1)

    def test_page_rank_accepts_webview_type_array_and_repeated_type_tokens(self):
        url = "http://tauri.localhost/#/"
        self.assertEqual(tappo_cdp._page_rank({"type": ["page"], "url": url}), 100)
        self.assertEqual(tappo_cdp._page_rank({"type": "page page page page", "url": url}), 100)
        self.assertEqual(tappo_cdp._page_rank({"type": ["browser", "page"], "url": url}), 100)
        self.assertEqual(tappo_cdp._page_rank({"type": ["browser"], "url": url}), -1)
        self.assertEqual(tappo_cdp._page_rank({"type": "service_worker", "url": url}), -1)

    def test_list_tappo_targets_accepts_embedded_wrapper_response(self):
        target = {
            "type": ["page"],
            "url": "http://tauri.localhost/#/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:41000/devtools/page/test",
        }
        with mock.patch.object(tappo_cdp, "_get_json", return_value={"targetInfos": [target]}):
            self.assertEqual(tappo_cdp.list_tappo_targets(41000), [target])

    def test_list_tappo_targets_accepts_whitespace_type_string(self):
        target = {
            "type": "page page page page",
            "url": "http://tauri.localhost/#/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:41000/devtools/page/test",
        }
        with mock.patch.object(tappo_cdp, "_get_json", return_value=[target]):
            self.assertEqual(tappo_cdp.list_tappo_targets(41000), [target])

    def test_no_unspecified_cdp_port_is_never_scanned(self):
        port, state, error = tappo_cdp.find_tappo_state()
        self.assertIsNone(port)
        self.assertIsNone(state)
        self.assertIn("кнопкой в Companion", error)

    def test_connection_status_distinguishes_idle_unmanaged_and_connected_states(self):
        self.assertIn("не запущен", tappo_cdp.format_connection_status(
            process_running=False, managed=False, connected=False
        ))
        self.assertIn("вне Companion", tappo_cdp.format_connection_status(
            process_running=True, managed=False, connected=False
        ))
        self.assertIn("Подключено к Tappo", tappo_cdp.format_connection_status(
            process_running=True, managed=True, connected=True
        ))

    def test_connection_status_exposes_retry_count_and_actual_failure_reason(self):
        status = tappo_cdp.format_connection_status(
            process_running=True,
            managed=True,
            connected=False,
            attempts=3,
            error="CDP endpoint timed out",
        )
        self.assertIn("повторная попытка 3", status)
        self.assertIn("CDP endpoint timed out", status)
        lost = tappo_cdp.format_connection_status(
            process_running=True, managed=True, connected=False,
            attempts=1, error="connection reset", recovered=True,
        )
        self.assertIn("Связь потеряна", lost)

    def test_connection_status_can_announce_recovery(self):
        status = tappo_cdp.format_connection_status(
            process_running=True, managed=True, connected=True, recovered=True
        )
        self.assertIn("Связь восстановлена", status)

    def test_nonstandard_webview_origin_is_accepted_as_candidate_then_app_is_verified(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1], timeout=2)
            target = {
                "type": "page",
                "url": "tauri://localhost/app",
                "webSocketDebuggerUrl": f"ws://127.0.0.1:{server.server_address[1]}/devtools/page/test",
            }
            with mock.patch.object(tappo_cdp, "list_tappo_targets", return_value=[target]):
                # The fake CDP server answers the in-page Vue/Pinia signature check.
                session.connect()
            session.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)

    def test_websocket_endpoint_must_use_the_assigned_local_port(self):
        session = tappo_cdp.TappoSession(41000)
        target = {
            "type": "page",
            "url": "http://tauri.localhost/#/",
            "webSocketDebuggerUrl": "ws://127.0.0.1:41001/devtools/page/test",
        }
        with mock.patch.object(tappo_cdp, "list_tappo_targets", return_value=[target]):
            with mock.patch.object(tappo_cdp, "_WebSocket") as websocket:
                with self.assertRaisesRegex(tappo_cdp.CDPError, "не совпадает"):
                    session.connect()
                websocket.assert_not_called()

    def test_state_expression_only_installs_a_passive_chest_observer(self):
        lowered = tappo_cdp.STATE_JS.lower()
        for forbidden in (".click(", ".emit(", "fetch(", "xmlhttprequest",
                          "localstorage.setitem", "websocket", "dispatchmousEvent".lower()):
            self.assertNotIn(forbidden, lowered)
        self.assertIn("document.addeventlistener('click'", lowered)
        self.assertIn("store.$onaction", lowered)
        self.assertIn("applychestclickconsume", lowered)

    def test_hidden_chest_reads_profile_expiry_without_hover_dom(self):
        expression = tappo_cdp.STATE_JS
        self.assertIn("user[side + '_treasure_chest']", expression)
        self.assertIn("profile-countdown", expression)
        self.assertIn("profile-ready-hint", expression)
        self.assertIn("hiddenChestHint(side)", expression)
        self.assertIn("CHEST_HINT_MAX_AGE_MS", expression)
        self.assertIn("inheritedReadyAt || {left: 0, right: 0}", expression)
        self.assertIn("profileHint.state !== 'hidden'", expression)

    def test_profile_countdown_is_cached_and_continues_without_hover(self):
        now = [100.0]
        cache = tappo_cdp.ChestTimerCache(clock=lambda: now[0])
        cache.update({"lower_chest": {"state": "profile-countdown", "remaining_ms": 65_000}})
        self.assertEqual(cache.format("lower"), "Осталось 01:05")
        now[0] += 12.0
        cache.update({"lower_chest": {"state": "hidden"}})
        self.assertEqual(cache.format("lower"), "Осталось 00:53")

    def test_profile_ready_hint_is_display_only_not_native_ready(self):
        cache = tappo_cdp.ChestTimerCache(clock=lambda: 100.0)
        cache.update({"lower_chest": {"state": "profile-ready-hint", "remaining_ms": 0}})
        self.assertEqual(cache.format("lower"), "Готово · проверь Tappo")
        self.assertEqual(cache._items["lower"]["kind"], "estimated_ready")
        self.assertNotEqual(cache._items["lower"]["kind"], "ready")

    def test_pet_target_selector_uses_live_tappo_dom(self):
        self.assertIn(".pet-dock .cat-wrap", tappo_cdp.PET_TARGET_JS)
        self.assertIn(".pet-dock", tappo_cdp.PET_TARGET_JS)
        self.assertIn("getBoundingClientRect", tappo_cdp.PET_TARGET_JS)
        self.assertIn("window.innerWidth", tappo_cdp.PET_TARGET_JS)
        self.assertNotIn("style.opacity", tappo_cdp.PET_TARGET_JS)
        self.assertNotIn(".click(", tappo_cdp.PET_TARGET_JS)

    def test_cdp_pet_click_dispatches_browser_input_without_cursor_api(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1])
            try:
                result = session.click_pet()
            finally:
                session.close()
            self.assertEqual(result["status"], "dispatched")
            self.assertEqual(result["selector"], ".pet-dock .cat-wrap")
            self.assertEqual(result["x"], 321.5)
            self.assertEqual(
                [event[0] for event in server.events],
                ["mouseMoved", "mousePressed", "mouseReleased"],
            )
            self.assertTrue(all(event[1:] == (321.5, 123.5) for event in server.events))
        finally:
            server.shutdown()
            server.server_close()

    def test_state_expression_reads_nickname_from_tappo_user_info(self):
        expression = tappo_cdp.STATE_JS
        self.assertIn("state.userInfo", expression)
        self.assertIn("'nickname'", expression)
        self.assertIn("'nickName'", expression)
        self.assertIn("nickname:nickname", expression)
        self.assertNotIn("environment:", expression)

    def test_read_state_preserves_nickname_returned_by_tappo(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1], timeout=2)
            try:
                state = session.read_state()
            finally:
                session.close()
            self.assertEqual(state.get("nickname"), "MirageUser")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)

    def test_countdown_is_checked_before_disabled_button(self):
        self.assertLess(
            tappo_cdp.STATE_JS.index("var cd = anchor.querySelector"),
            tappo_cdp.STATE_JS.index("var button = anchor.querySelector"),
        )

    def test_format_chest_countdown(self):
        self.assertEqual(
            tappo_cdp.format_chest({"state": "countdown", "remaining_ms": 65001}),
            "Осталось 01:06",
        )

    def test_format_chest_ready(self):
        self.assertEqual(tappo_cdp.format_chest({"state": "ready"}), "Готов к открытию")

    def test_format_chest_hidden(self):
        self.assertEqual(tappo_cdp.format_chest({"state": "hidden"}), "Ожидание обнаружения")

    def test_format_profile_chest_hint_and_countdown(self):
        self.assertEqual(
            tappo_cdp.format_chest({"state": "profile-countdown", "remaining_ms": 65_001}),
            "Осталось 01:06",
        )
        self.assertEqual(
            tappo_cdp.format_chest({"state": "profile-ready-hint"}),
            "Готово · проверь Tappo",
        )

    def test_countdown_continues_after_hover_tooltip_disappears(self):
        now = [100.0]
        cache = tappo_cdp.ChestTimerCache(clock=lambda: now[0])
        cache.update({"lower_chest": {"state": "countdown", "remaining_ms": 65_000}})
        self.assertEqual(cache.format("lower"), "Осталось 01:05")

        now[0] += 12.0
        cache.update({"lower_chest": {"state": "hidden"}})
        self.assertEqual(cache.format("lower"), "Осталось 00:53")

    def test_cached_timer_survives_missing_snapshot(self):
        now = [100.0]
        cache = tappo_cdp.ChestTimerCache(clock=lambda: now[0])
        cache.update({"upper_chest": {"state": "countdown", "remaining_ms": 10_000}})
        now[0] += 4.0
        cache.update(None)
        self.assertEqual(cache.format("upper"), "Осталось 00:06")

    def test_countdown_reaches_estimated_ready_state(self):
        now = [100.0]
        cache = tappo_cdp.ChestTimerCache(clock=lambda: now[0])
        cache.update({"upper_chest": {"state": "countdown", "remaining_ms": 2_000}})
        now[0] += 2.1
        cache.update({"upper_chest": {"state": "hidden"}})
        self.assertEqual(cache.format("upper"), "Готово · проверь Tappo")

    def test_newly_observed_countdown_corrects_previous_estimate(self):
        now = [100.0]
        cache = tappo_cdp.ChestTimerCache(clock=lambda: now[0])
        cache.update({"lower_chest": {"state": "countdown", "remaining_ms": 5_000}})
        now[0] += 3.0
        cache.update({"lower_chest": {"state": "countdown", "remaining_ms": 20_000}})
        self.assertEqual(cache.format("lower"), "Осталось 00:20")

    def test_chest_caches_are_independent_and_verified_ready_persists(self):
        cache = tappo_cdp.ChestTimerCache(clock=lambda: 100.0)
        cache.update({
            "lower_chest": {"state": "ready", "remaining_ms": 0},
            "upper_chest": {"state": "countdown", "remaining_ms": 60_000},
        })
        cache.update({"lower_chest": {"state": "hidden"}, "upper_chest": {"state": "hidden"}})
        self.assertEqual(cache.format("lower"), "Готов к открытию")
        self.assertEqual(cache.format("upper"), "Осталось 01:00")

    def test_chest_click_expression_is_scoped_to_one_native_button(self):
        expression = tappo_cdp.chest_click_expression("left", 1000)
        self.assertIn("var side = \"left\"", expression)
        self.assertIn(".reward-anchor--' + side", expression)
        self.assertIn(".reward-btn", expression)
        self.assertIn("button.click()", expression)
        self.assertIn("balance < minimumBalance", expression)
        self.assertIn("button.disabled", expression)
        self.assertNotIn("fetch(", expression.lower())
        self.assertNotIn("websocket", expression.lower())

    def test_chest_click_ignores_overlay_visual_settings(self):
        expression = tappo_cdp.chest_click_expression("right", 1000)
        lowered = expression.lower()
        self.assertIn("button.click()", expression)
        self.assertIn("button.disabled", expression)
        self.assertNotIn("getcomputedstyle", lowered)
        self.assertNotIn("getboundingclientrect", lowered)
        self.assertNotIn("style.opacity", lowered)
        self.assertNotIn("style.visibility", lowered)
        self.assertNotIn("style.display", lowered)

    def test_chest_click_expression_rejects_unknown_side_and_bad_balance(self):
        with self.assertRaises(ValueError):
            tappo_cdp.chest_click_expression("center", 1000)
        with self.assertRaises(ValueError):
            tappo_cdp.chest_click_expression("right", 0)
        with self.assertRaises(ValueError):
            tappo_cdp.chest_click_expression("right", True)

    def test_cdp_native_chest_click_returns_page_confirmation(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1], timeout=2)
            try:
                session.connect()
                result = session.click_ready_chest("right", 1000)
            finally:
                session.close()
            self.assertEqual(result["status"], "clicked")
            self.assertEqual(result["side"], "right")
            self.assertEqual(result["balance_before"], 1234)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)


    def test_chest_collection_status_covers_each_lifecycle_stage(self):
        self.assertEqual(
            tappo_cdp.format_chest_collection_status("lower", "detected"),
            "Обнаружен нижний сундук",
        )
        self.assertIn("ожидание готовности",
                      tappo_cdp.format_chest_collection_status("upper", "waiting"))
        self.assertIn("1/5", tappo_cdp.format_chest_collection_status(
            "lower", "attempt", attempt=1, maximum=5
        ))
        self.assertIn("ожидаю подтверждения Tappo",
                      tappo_cdp.format_chest_collection_status("upper", "confirming"))
        self.assertIn("подтвердил сбор", tappo_cdp.format_chest_collection_status(
            "lower", "success", detail="таймер обновлён"
        ))
        self.assertIn("ошибка", tappo_cdp.format_chest_collection_status(
            "upper", "error", attempt=3, maximum=5, detail="тайм-аут CDP"
        ).casefold())
        self.assertIn("приостановлен", tappo_cdp.format_chest_collection_status(
            "upper", "paused", maximum=5
        ))

    def test_chest_collection_status_rejects_unknown_side_or_phase(self):
        with self.assertRaises(ValueError):
            tappo_cdp.format_chest_collection_status("middle", "ready")
        with self.assertRaises(ValueError):
            tappo_cdp.format_chest_collection_status("lower", "unknown")

    def test_chest_open_confirmation_requires_a_real_tappo_signal(self):
        self.assertEqual(
            tappo_cdp.chest_open_confirmation("countdown", 100, 100),
            "таймер сундука обновлён",
        )
        self.assertEqual(
            tappo_cdp.chest_open_confirmation("profile-countdown", 100, 100),
            "таймер сундука обновлён",
        )
        self.assertEqual(
            tappo_cdp.chest_open_confirmation("ready", 100, 1100),
            "Tappo подтвердил расход кликов",
        )
        self.assertIsNone(tappo_cdp.chest_open_confirmation("ready", 100, 1099))
        self.assertIsNone(tappo_cdp.chest_open_confirmation("ready", True, 1100))
        self.assertIsNone(tappo_cdp.chest_open_confirmation([], 100, 1100))
        self.assertIsNone(tappo_cdp.chest_open_confirmation("hidden", 100, 1100))

    def test_cdp_reads_state_from_matching_local_target(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1], timeout=2)
            try:
                session.connect()
                state = session.read_state()
            finally:
                session.close()
            self.assertEqual(state["balance"], 1234)
            self.assertEqual(state["current_clicks"], 2400)
            self.assertEqual(state["upper_chest"]["state"], "ready")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)


    def test_tappo_session_reuses_websocket_for_repeated_state_reads(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1], timeout=2)
            try:
                session.connect()
                self.assertEqual(server.websocket_handshakes, 1)
                for _ in range(4):
                    state = session.read_state()
                    self.assertTrue(state["logged_in"])
                self.assertEqual(server.websocket_handshakes, 1)
                self.assertEqual(
                    sum(1 for method, _params in server.commands if method == "Runtime.evaluate"),
                    5,  # one target validation plus four snapshots
                )
            finally:
                session.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)

    def test_command_batch_preserves_order_for_pet_input_events(self):
        server = _FakeCDPServer(("127.0.0.1", 0), _FakeCDPHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            session = tappo_cdp.TappoSession(server.server_address[1], timeout=2)
            try:
                session.connect()
                point = {"x": 321.5, "y": 123.5, "modifiers": 0, "pointerType": "mouse"}
                results = session.command_batch([
                    ("Input.dispatchMouseEvent", {**point, "type": "mouseMoved"}),
                    ("Input.dispatchMouseEvent", {
                        **point, "type": "mousePressed", "button": "left",
                        "buttons": 1, "clickCount": 1,
                    }),
                    ("Input.dispatchMouseEvent", {
                        **point, "type": "mouseReleased", "button": "left",
                        "buttons": 0, "clickCount": 1,
                    }),
                ])
                self.assertEqual(results, [{}, {}, {}])
                self.assertEqual(
                    [event[0] for event in server.events],
                    ["mouseMoved", "mousePressed", "mouseReleased"],
                )
            finally:
                session.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)


if __name__ == "__main__":
    unittest.main()
