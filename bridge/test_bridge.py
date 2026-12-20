import json
import os
import re
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import bridge  # noqa: E402

TOKEN = "test-token-123"
RCON_PASSWORD = "rcon-pw"
CMD_ID_RE = re.compile(r"^[0-9]{13}-[0-9a-f]{6}$")

DEFAULT_PLAYERS = (
    "Players on server:\n"
    "[#] [IP Address]:[Port] [Ping] [GUID] [Name]\n"
    "--------------------------------------------------\n"
    "0   192.0.2.5:2304   42   0123456789abcdef0123456789abcdef(OK)   Alice\n"
    "1   192.0.2.6:2304   77   0123456789abcdef0123456789abcdef(?)   Bob\n"
)


class FakeRconServer:
    def __init__(
        self,
        password=RCON_PASSWORD,
        players_text=DEFAULT_PLAYERS,
        multipart=False,
        send_server_message=False,
        ignore_players=False,
    ):
        self.password = password
        self.players_text = players_text
        self.multipart = multipart
        self.send_server_message = send_server_message
        self.ignore_players = ignore_players
        self.msg_seq = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]
        self.lock = threading.Lock()
        self.received = []
        self.commands = []
        self.acks = []
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _send(self, addr, payload):
        self.sock.sendto(bridge.be_encode(payload), addr)

    def _run(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                break
            payload = bridge.be_decode(data)
            if payload is None:
                continue
            with self.lock:
                self.received.append(payload)
            ptype = payload[0]
            if ptype == 0x00:
                ok = payload[1:].decode("utf-8", errors="ignore") == self.password
                self._send(addr, b"\x00" + (b"\x01" if ok else b"\x00"))
            elif ptype == 0x01:
                seq = payload[1]
                cmd = payload[2:].decode("utf-8", errors="ignore")
                with self.lock:
                    self.commands.append((seq, cmd))
                    players_text = self.players_text
                if cmd == "players" and self.ignore_players:
                    continue
                if cmd == "players":
                    response = players_text.encode("utf-8")
                else:
                    response = b""
                if self.send_server_message:
                    self.msg_seq = (self.msg_seq + 1) & 0xFF
                    self._send(
                        addr, b"\x02" + bytes([self.msg_seq]) + b"Serverhinweis"
                    )
                if self.multipart and cmd == "players":
                    n = max(1, len(response) // 3)
                    chunks = [response[:n], response[n : 2 * n], response[2 * n :]]
                    chunks = [c for c in chunks if c] or [b""]
                    total = len(chunks)
                    order = [1, 0] + list(range(2, total)) if total >= 2 else [0]
                    for idx in order:
                        header = bytes([0x00, total, idx])
                        self._send(
                            addr,
                            b"\x01" + bytes([seq]) + header + chunks[idx],
                        )
                else:
                    self._send(addr, b"\x01" + bytes([seq]) + response)
            elif ptype == 0x02:
                with self.lock:
                    self.acks.append(payload)

    def snapshot_commands(self):
        with self.lock:
            return list(self.commands)

    def snapshot_acks(self):
        with self.lock:
            return list(self.acks)

    def stop(self):
        self.running = False
        self.thread.join(timeout=2)
        self.sock.close()


class FakeScript:
    def __init__(self, cmd_dir: Path, res_dir: Path):
        self.cmd_dir = cmd_dir
        self.res_dir = res_dir
        self.seen = []
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self.stop_event.is_set():
            for path in sorted(self.cmd_dir.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                self.seen.append(data)
                try:
                    path.unlink()
                except OSError:
                    pass
                code = "healed" if data.get("type") == "heal" else "teleported"
                result = {
                    "id": data.get("id", ""),
                    "ok": 1,
                    "code": code,
                    "params": {},
                    "message": bridge.script_message(code),
                }
                (self.res_dir / f"{data.get('id', '')}.json").write_text(
                    json.dumps(result), encoding="utf-8"
                )
            self.stop_event.wait(0.02)

    def stop(self):
        self.stop_event.set()
        self.thread.join(timeout=2)


class BridgeFixture:
    def __init__(
        self,
        *,
        rcon_players=DEFAULT_PLAYERS,
        rcon_multipart=False,
        rcon_server_message=False,
        rcon_ignore_players=False,
        command_timeout=0.5,
        rcon_cache_ttl=15.0,
        rcon_available=True,
    ):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.token_file = self.root / "token"
        self.password_file = self.root / "rcon-password"
        self.token_file.write_text(TOKEN + "\n", encoding="utf-8")
        self.password_file.write_text(RCON_PASSWORD + "\n", encoding="utf-8")
        self.profiles_dir = self.root / "profiles"
        self.colony_dir = self.profiles_dir / "colony"
        self.map_dir = self.root / "map"
        self.mission_dir = self.root / "mission"
        self.log_file = self.root / "log.jsonl"

        self.rcon = FakeRconServer(
            players_text=rcon_players,
            multipart=rcon_multipart,
            send_server_message=rcon_server_message,
            ignore_players=rcon_ignore_players,
        )
        env = {
            "BRIDGE_HOST": "127.0.0.1",
            "BRIDGE_PORT": "0",
            "BRIDGE_TOKEN_FILE": str(self.token_file),
            "PROFILES_DIR": str(self.profiles_dir),
            "MAP_DIR": str(self.map_dir),
            "MISSION_DIR": str(self.mission_dir),
            "RCON_HOST": "127.0.0.1",
            "RCON_PORT": str(self.rcon.port),
            "RCON_PASSWORD_FILE": str(
                self.password_file if rcon_available else self.root / "missing-rcon"
            ),
            "LOG_FILE": str(self.log_file),
            "MAX_PLAYERS": "30",
        }
        self.env = env
        self.app = bridge.BridgeApp(
            env,
            command_timeout=command_timeout,
            rcon_timeout=0.1,
            rcon_retries=2,
            rcon_cache_ttl=rcon_cache_ttl,
        )
        self.server = bridge.BridgeServer(("127.0.0.1", 0), self.app)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.thread.start()
        self.script = None

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self.port}"

    def start_script(self):
        self.script = FakeScript(self.app.cmd_dir, self.app.res_dir)
        return self.script

    def request_raw(self, path, headers=None, method="GET"):
        req = urllib.request.Request(self.base_url + path, method=method)
        req.add_header("Authorization", f"Bearer {TOKEN}")
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, dict(response.headers), response.read()
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, dict(exc.headers), exc.read()
            finally:
                exc.close()

    def request(self, method, path, body=None, token=TOKEN, raw_body=None):
        data = None
        if raw_body is not None:
            data = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, method=method)
        if token is not None:
            req.add_header("Authorization", f"Bearer {token}")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw), raw
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read().decode("utf-8")
                return exc.code, json.loads(raw), raw
            finally:
                exc.close()

    def close(self):
        if self.script is not None:
            self.script.stop()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.rcon.stop()
        self.tempdir.cleanup()


class BridgeTestBase(unittest.TestCase):
    fixture_kwargs = {}

    def setUp(self):
        self.fx = BridgeFixture(**self.fixture_kwargs)

    def tearDown(self):
        self.fx.close()


class BasicTests(BridgeTestBase):
    def test_timeouts_and_cache_defaults(self):
        self.assertEqual(bridge.BridgeHandler.timeout, 10)
        self.assertEqual(bridge.DEFAULT_RCON_CACHE_TTL, 15.0)

    def test_health_and_token(self):
        status, data, _ = self.fx.request("GET", "/health", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True})

        status, data, _ = self.fx.request("GET", "/state", token=None)
        self.assertEqual(status, 401)
        self.assertFalse(data["ok"])

        status, data, _ = self.fx.request("GET", "/state", token="wrong")
        self.assertEqual(status, 401)
        self.assertFalse(data["ok"])

        status, data, _ = self.fx.request("POST", "/rcon/say", {"text": "Hi"}, token=None)
        self.assertEqual(status, 401)
        self.assertFalse(data["ok"])

    def test_startup_clears_cmd_and_res_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            token_file = root / "token"
            token_file.write_text(TOKEN + "\n", encoding="utf-8")
            password_file = root / "rcon-password"
            password_file.write_text(RCON_PASSWORD + "\n", encoding="utf-8")
            profiles = root / "profiles"
            colony = profiles / "colony"
            cmd_dir = colony / "cmd"
            res_dir = colony / "res"
            cmd_dir.mkdir(parents=True)
            res_dir.mkdir()
            for name in ("old.json", ".old.tmp"):
                (cmd_dir / name).write_text("x", encoding="utf-8")
            for name in ("old.json", ".old.tmp"):
                (res_dir / name).write_text("x", encoding="utf-8")
            env = {
                "BRIDGE_HOST": "127.0.0.1",
                "BRIDGE_PORT": "0",
                "BRIDGE_TOKEN_FILE": str(token_file),
                "PROFILES_DIR": str(profiles),
                "RCON_HOST": "127.0.0.1",
                "RCON_PORT": "2310",
                "RCON_PASSWORD_FILE": str(password_file),
                "LOG_FILE": str(root / "log.jsonl"),
                "MAX_PLAYERS": "30",
            }
            bridge.BridgeApp(env)
            self.assertEqual(list(cmd_dir.iterdir()), [])
            self.assertEqual(list(res_dir.iterdir()), [])

    def test_input_validation(self):
        bad_commands = [
            {"type": "teleport", "uid": "bad/id", "x": 1, "z": 2},
            {"type": "teleport", "uid": "ok", "x": -1, "z": 2},
            {"type": "teleport", "uid": "ok", "x": "1", "z": 2},
            {"type": "spawn", "item": "bad name", "count": 1, "mode": "ground", "x": 1, "z": 2},
            {"type": "spawn", "item": "AKM", "count": 0, "mode": "ground", "x": 1, "z": 2},
            {"type": "spawn", "item": "AKM", "count": 21, "mode": "ground", "x": 1, "z": 2},
            {"type": "spawn", "item": "AKM", "count": True, "mode": "ground", "x": 1, "z": 2},
            {"type": "spawn", "item": "AKM", "count": 1, "mode": "near"},
            {"type": "heal", "uid": ""},
            {"type": "notify", "uid": "", "text": "line1\nline2"},
            {"type": "unknown"},
            {"id": "123", "type": "heal", "uid": "ok"},
        ]
        for body in bad_commands:
            with self.subTest(body=body):
                status, data, _ = self.fx.request("POST", "/command", body)
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])
                self.assertEqual(data["code"], "bad_request")
                self.assertIsInstance(data["params"].get("field"), str)
                self.assertIsInstance(data["message"], str)

        status, data, _ = self.fx.request("POST", "/command", raw_body="{broken")
        self.assertEqual(status, 400)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "bad_request")

        big = json.dumps({"type": "notify", "uid": "", "text": "x" * (65 * 1024)})
        status, data, _ = self.fx.request("POST", "/command", raw_body=big)
        self.assertEqual(status, 413)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "bad_request")

        bad_rcon = [
            ("/rcon/kick", {"rconId": 0, "name": "Alice", "reason": "a\nb"}),
            ("/rcon/kick", {"rconId": "0", "name": "Alice", "reason": "x"}),
            ("/rcon/kick", {"rconId": 0, "name": "", "reason": "x"}),
            ("/rcon/ban", {"rconId": 0, "name": "Alice", "minutes": -1, "reason": "x"}),
            ("/rcon/ban", {"rconId": 0, "name": "Alice", "minutes": 1, "reason": "a\rb"}),
            ("/rcon/say", {"text": "a\nb"}),
            ("/rcon/say", {"text": ""}),
        ]
        for path, body in bad_rcon:
            with self.subTest(path=path, body=body):
                status, data, _ = self.fx.request("POST", path, body)
                self.assertEqual(status, 400)
                self.assertFalse(data["ok"])
                self.assertEqual(data["code"], "bad_request")
                self.assertIsInstance(data["params"].get("field"), str)

        self.assertEqual(self.fx.rcon.snapshot_commands(), [])


class StateTests(BridgeTestBase):
    def _write_state(self, players, age=0.0):
        state = {
            "seq": 1,
            "world": "testworld",
            "worldSize": 1000.0,
            "hour": 14,
            "minute": 5,
            "players": players,
        }
        path = self.fx.app.state_path
        path.write_text(json.dumps(state), encoding="utf-8")
        if age:
            now = time.time()
            os.utime(path, (now - age, now - age))

    def test_broken_state_keeps_last_good_and_strips_ip(self):
        self._write_state(
            [
                {
                    "uid": "uid-1",
                    "steam64": "76561190000000001",
                    "name": "Alice",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "dir": 180.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                }
            ]
        )
        status, data, raw = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertTrue(data["scriptActive"])
        self.assertTrue(data["online"])
        self.assertEqual(data["maxPlayers"], 30)
        self.assertEqual(len(data["players"]), 1)
        player = data["players"][0]
        self.assertEqual(player["uid"], "uid-1")
        self.assertEqual(player["rconId"], 0)
        self.assertEqual(player["ping"], 42)
        self.assertNotIn("192.0.2.5", raw)
        self.assertNotIn("ip", player)

        self.fx.app.state_path.write_text('{"seq": 2, "players": [', encoding="utf-8")
        status, data, raw = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertTrue(data["scriptActive"])
        self.assertEqual(data["players"][0]["name"], "Alice")
        self.assertEqual(data["players"][0]["rconId"], 0)
        self.assertNotIn("192.0.2.5", raw)

    def test_stale_state_uses_only_rcon_players(self):
        self._write_state(
            [
                {
                    "uid": "uid-1",
                    "steam64": "76561190000000001",
                    "name": "Alice",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "dir": 180.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                }
            ],
            age=60.0,
        )
        status, data, raw = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertFalse(data["scriptActive"])
        self.assertGreater(data["ageSeconds"], 15)
        self.assertEqual(
            data["players"],
            [
                {"rconId": 0, "name": "Alice", "ping": 42},
                {"rconId": 1, "name": "Bob", "ping": 77},
            ],
        )
        self.assertNotIn("x", data["players"][0])
        self.assertNotIn("192.0.2.5", raw)

    def test_duplicate_names_get_no_rcon_id(self):
        self._write_state(
            [
                {
                    "uid": "uid-1",
                    "steam64": "s1",
                    "name": "Alice",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "dir": 0.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                },
                {
                    "uid": "uid-2",
                    "steam64": "s2",
                    "name": "Alice",
                    "x": 4.0,
                    "y": 5.0,
                    "z": 6.0,
                    "dir": 0.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                },
            ]
        )
        status, data, _ = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        for player in data["players"]:
            self.assertIsNone(player["rconId"])
            self.assertIsNone(player["ping"])

    def test_state_uses_old_cache_while_rcon_busy(self):
        self._write_state(
            [
                {
                    "uid": "uid-1",
                    "steam64": "76561190000000001",
                    "name": "Alice",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "dir": 0.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                }
            ]
        )
        status, first, _ = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertEqual(first["players"][0]["rconId"], 0)
        commands_before = len(self.fx.rcon.snapshot_commands())

        acquired = threading.Event()
        release = threading.Event()

        def hold_lock():
            with self.fx.app.rcon.lock:
                acquired.set()
                release.wait(1.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        holder.start()
        self.assertTrue(acquired.wait(1.0))
        try:
            started = time.monotonic()
            status, data, _ = self.fx.request("GET", "/state")
            elapsed = time.monotonic() - started
        finally:
            release.set()
            holder.join(timeout=2)

        self.assertEqual(status, 200)
        self.assertLess(elapsed, 0.3)
        self.assertEqual(data["players"][0]["name"], "Alice")
        self.assertEqual(data["players"][0]["rconId"], 0)
        self.assertEqual(len(self.fx.rcon.snapshot_commands()), commands_before)


class RconFailureTests(BridgeTestBase):
    fixture_kwargs = {"rcon_ignore_players": True}

    def test_state_caches_rcon_failure(self):
        status, data, _ = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertFalse(data["online"])
        commands = self.fx.rcon.snapshot_commands()
        players_attempts = sum(1 for _, cmd in commands if cmd == "players")
        self.assertGreaterEqual(players_attempts, 1)

        started = time.monotonic()
        status, data, _ = self.fx.request("GET", "/state")
        elapsed = time.monotonic() - started
        self.assertEqual(status, 200)
        self.assertFalse(data["online"])
        self.assertLess(elapsed, 0.2)
        commands = self.fx.rcon.snapshot_commands()
        self.assertEqual(
            sum(1 for _, cmd in commands if cmd == "players"), players_attempts
        )


class CommandTests(BridgeTestBase):
    fixture_kwargs = {"command_timeout": 0.25}

    def test_command_answer_with_fake_script_thread(self):
        script = self.fx.start_script()
        body = {
            "type": "teleport",
            "uid": "uid-1",
            "x": 12.5,
            "z": 34.25,
        }
        status, data, _ = self.fx.request("POST", "/command", body)
        self.assertEqual(status, 200)
        self.assertEqual(
            data,
            {
                "ok": True,
                "code": "teleported",
                "params": {},
                "message": "Player teleported.",
            },
        )

        self.assertEqual(len(script.seen), 1)
        sent = script.seen[0]
        self.assertRegex(sent["id"], CMD_ID_RE)
        self.assertEqual(sent["type"], "teleport")
        self.assertEqual(sent["uid"], "uid-1")
        self.assertEqual(sent["x"], 12.5)
        self.assertEqual(sent["z"], 34.25)
        self.assertEqual(sent["item"], "")
        self.assertEqual(sent["count"], 0)
        self.assertEqual(sent["mode"], "")
        self.assertEqual(sent["text"], "")
        self.assertEqual(list(self.fx.app.cmd_dir.glob("*.json")), [])
        self.assertEqual(
            list(self.fx.app.res_dir.glob(f"{sent['id']}.json")), []
        )

    def test_command_timeout_returns_504_and_deletes_file(self):
        body = {"type": "heal", "uid": "uid-1"}
        status, data, _ = self.fx.request("POST", "/command", body)
        self.assertEqual(status, 504)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "timeout")
        self.assertEqual(data["params"], {})
        self.assertEqual(
            data["message"],
            "The script did not answer; the command was discarded.",
        )
        self.assertEqual(list(self.fx.app.cmd_dir.glob("*.json")), [])

    def test_command_timeout_after_file_was_picked_up(self):
        picked = threading.Event()

        def pick_file():
            deadline = time.time() + 2.0
            while time.time() < deadline:
                for path in sorted(self.fx.app.cmd_dir.glob("*.json")):
                    try:
                        path.unlink()
                    except OSError:
                        continue
                    picked.set()
                    return
                time.sleep(0.01)

        picker = threading.Thread(target=pick_file, daemon=True)
        picker.start()
        body = {"type": "heal", "uid": "uid-1"}
        status, data, _ = self.fx.request("POST", "/command", body)
        picker.join(timeout=2)
        self.assertTrue(picked.is_set())
        self.assertEqual(status, 504)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "timeout")
        self.assertEqual(
            data["message"],
            "The command was picked up but not confirmed. Check before repeating it.",
        )
        self.assertEqual(list(self.fx.app.cmd_dir.glob("*.json")), [])


class RconTests(BridgeTestBase):
    def test_parse_rcon_players_real_format(self):
        text = (
            "Players on server:\n"
            "[#] [IP Address]:[Port] [Ping] [GUID] [Name]\n"
            "--------------------------------------------------\n"
            "1   192.0.2.5:57374    84   0123456789abcdef0123456789abcdef(?)  Survivor\n"
            "0   192.0.2.6:33417   66   0123456789abcdef0123456789abcdef(OK)  Name With Spaces\n"
            "2   192.0.2.7:2304    -1   -  Waiting (Lobby)\n"
            "(2 players in total)\n"
        )
        self.assertEqual(
            bridge.parse_rcon_players(text),
            [
                {"rconId": 1, "name": "Survivor", "ping": 84},
                {"rconId": 0, "name": "Name With Spaces", "ping": 66},
                {"rconId": 2, "name": "Waiting", "ping": -1},
            ],
        )

    def test_empty_reason_becomes_admin(self):
        status, data, _ = self.fx.request(
            "POST", "/rcon/kick", {"rconId": 0, "name": "Alice", "reason": ""}
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        status, data, _ = self.fx.request(
            "POST",
            "/rcon/ban",
            {"rconId": 1, "name": "Bob", "minutes": 60, "reason": "  "},
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])
        commands = [cmd for _, cmd in self.fx.rcon.snapshot_commands()]
        self.assertIn("kick 0 Admin", commands)
        self.assertIn("ban 1 60 Admin", commands)

    def test_rcon_players_multipart_server_message_and_cache(self):
        fx = BridgeFixture(
            rcon_multipart=True,
            rcon_server_message=True,
            rcon_cache_ttl=5.0,
        )
        try:
            players = fx.app.rcon.get_players()
            self.assertEqual(
                players,
                [
                    {"rconId": 0, "name": "Alice", "ping": 42},
                    {"rconId": 1, "name": "Bob", "ping": 77},
                ],
            )
            self.assertNotIn("192.0.2.5", json.dumps(players))
            self.assertNotIn("192.0.2.6", json.dumps(players))

            deadline = time.time() + 2.0
            while time.time() < deadline:
                acks = fx.rcon.snapshot_acks()
                if acks:
                    break
                time.sleep(0.02)
            acks = fx.rcon.snapshot_acks()
            self.assertTrue(acks)
            self.assertEqual(acks[0][:1], b"\x02")
            self.assertEqual(len(acks[0]), 2)

            commands_after_first = fx.rcon.snapshot_commands()
            self.assertEqual(len(commands_after_first), 1)
            self.assertEqual(commands_after_first[0][1], "players")

            players_cached = fx.app.rcon.get_players()
            self.assertEqual(players_cached, players)
            self.assertEqual(len(fx.rcon.snapshot_commands()), 1)

            fx.app.rcon.get_players(force=True)
            self.assertEqual(len(fx.rcon.snapshot_commands()), 2)
        finally:
            fx.close()

    def test_kick_ban_say_and_log(self):
        status, data, _ = self.fx.request(
            "POST",
            "/rcon/kick",
            {"rconId": 0, "name": "Alice", "reason": "test reason"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        status, data, _ = self.fx.request(
            "POST",
            "/rcon/ban",
            {"rconId": 1, "name": "Bob", "minutes": 60, "reason": "rule"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        status, data, _ = self.fx.request(
            "POST", "/rcon/say", {"text": "Hello everyone"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["ok"])

        commands = [cmd for _, cmd in self.fx.rcon.snapshot_commands()]
        self.assertIn("players", commands)
        self.assertIn("kick 0 test reason", commands)
        self.assertIn("ban 1 60 rule", commands)
        self.assertIn("say -1 Hello everyone", commands)
        # players, kick, players, ban, say -> 5 commands, one login per action
        self.assertEqual(len(commands), 5)

        status, log_data, _ = self.fx.request("GET", "/log?limit=2")
        self.assertEqual(status, 200)
        self.assertEqual(len(log_data), 2)
        self.assertEqual(log_data[0]["action"], "say")
        self.assertEqual(log_data[1]["action"], "ban")
        self.assertIn("ts", log_data[0])
        self.assertIn("detail", log_data[0])
        self.assertTrue(log_data[0]["ok"])
        self.assertEqual(log_data[0]["code"], "said")
        self.assertEqual(log_data[0]["params"], {})
        self.assertEqual(log_data[0]["message"], "Message sent.")
        self.assertEqual(log_data[1]["code"], "banned")
        self.assertEqual(log_data[1]["params"], {"name": "Bob", "minutes": 60})

        status, bad, _ = self.fx.request("GET", "/log?limit=0")
        self.assertEqual(status, 400)
        self.assertFalse(bad["ok"])

    def test_kick_wrong_assignment_409_with_fresh_check(self):
        # Fill the cache
        status, data, _ = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertEqual(len(self.fx.rcon.snapshot_commands()), 1)

        self.fx.rcon.players_text = (
            "Players on server:\n"
            "0   192.0.2.5:2304   42   0123456789abcdef0123456789abcdef(OK)   NewName\n"
        )
        status, data, _ = self.fx.request(
            "POST",
            "/rcon/kick",
            {"rconId": 0, "name": "Alice", "reason": "x"},
        )
        self.assertEqual(status, 409)
        self.assertFalse(data["ok"])
        commands = [cmd for _, cmd in self.fx.rcon.snapshot_commands()]
        self.assertNotIn("kick 0 x", commands)
        # Fresh players command despite the cache
        self.assertGreaterEqual(commands.count("players"), 2)


class ScriptResultTests(unittest.TestCase):
    def test_new_script_result_shape(self):
        result = bridge.normalize_script_result(
            {
                "id": "1",
                "ok": 1,
                "code": "spawned_near",
                "item": "Apple",
                "count": 2,
                "dropped": 0,
            }
        )
        self.assertEqual(
            result,
            {
                "ok": True,
                "code": "spawned_near",
                "params": {"item": "Apple", "count": 2},
                "message": "2 x Apple spawned near the player.",
            },
        )
        result = bridge.normalize_script_result(
            {
                "ok": 1,
                "code": "spawned_inventory_partly",
                "item": "Apple",
                "count": 2,
                "dropped": 1,
            }
        )
        self.assertEqual(
            result["params"],
            {"item": "Apple", "count": 2, "dropped": 1},
        )
        self.assertIn("1 on the ground", result["message"])

    def test_result_with_only_message_is_preserved(self):
        result = bridge.normalize_script_result(
            {"ok": 1, "message": "Legacy answer"}
        )
        self.assertEqual(
            result,
            {
                "ok": True,
                "code": "",
                "params": {},
                "message": "Legacy answer",
            },
        )
        result = bridge.normalize_script_result({"ok": 0, "message": "Legacy error"})
        self.assertEqual(result["ok"], False)
        self.assertEqual(result["code"], "")
        self.assertEqual(result["params"], {})
        self.assertEqual(result["message"], "Legacy error")

class ApiFeatureTests(BridgeTestBase):
    def _write_state(self, world="testworld", size=1000.0):
        state = {
            "seq": 1,
            "world": world,
            "worldSize": size,
            "hour": 12,
            "minute": 0,
            "players": [
                {
                    "uid": "uidA=",
                    "steam64": "76561190000000001",
                    "name": "Alice",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "dir": 0.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                }
            ],
        }
        self.fx.app.state_path.write_text(json.dumps(state), encoding="utf-8")

    def test_map_endpoints_and_etag(self):
        self._write_state()
        self.fx.map_dir.mkdir(parents=True, exist_ok=True)
        (self.fx.map_dir / "testworld.json").write_text(
            json.dumps(
                {
                    "world": "testworld",
                    "worldSize": 1000.0,
                    "image": "testworld.webp",
                    "version": "abc123",
                }
            ),
            encoding="utf-8",
        )
        (self.fx.map_dir / "testworld.webp").write_bytes(b"RIFFwebp")
        (self.fx.map_dir / "testworld.places.json").write_text(
            json.dumps(
                [
                    {"name": "Alpha", "type": "town", "x": 10, "z": 20},
                    {"name": "Bad", "type": "town", "x": "x", "z": 1},
                ]
            ),
            encoding="utf-8",
        )
        status, data, _ = self.fx.request("GET", "/map")
        self.assertEqual(status, 200)
        self.assertEqual(
            data,
            {
                "world": "testworld",
                "worldSize": 1000.0,
                "hasImage": True,
                "version": "abc123",
            },
        )
        status, data, _ = self.fx.request("GET", "/map/places")
        self.assertEqual(
            data, [{"name": "Alpha", "type": "town", "x": 10, "z": 20}]
        )
        status, headers, body = self.fx.request_raw("/map/image")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"RIFFwebp")
        self.assertEqual(headers.get("Content-Type"), "image/webp")
        self.assertEqual(headers.get("ETag"), '"abc123"')
        status, headers, body = self.fx.request_raw(
            "/map/image", {"If-None-Match": '"abc123"'}
        )
        self.assertEqual(status, 304)

        self._write_state(world="../escape")
        status, data, _ = self.fx.request("GET", "/map")
        self.assertFalse(data["hasImage"])
        self.assertIsNone(data["version"])
        status, data, _ = self.fx.request("GET", "/map/places")
        self.assertEqual(data, [])
        status, data, _ = self.fx.request("GET", "/map/image")
        self.assertEqual(status, 404)
        self.assertEqual(data["code"], "no_map")

    def test_map_without_image(self):
        self._write_state()
        status, data, _ = self.fx.request("GET", "/map")
        self.assertEqual(status, 200)
        self.assertFalse(data["hasImage"])
        self.assertIsNone(data["version"])
        status, data, _ = self.fx.request("GET", "/map/places")
        self.assertEqual(data, [])
        status, data, _ = self.fx.request("GET", "/map/image")
        self.assertEqual(status, 404)
        self.assertFalse(data["ok"])
        self.assertEqual(data["code"], "no_map")

    def test_items_endpoint_reads_mission_and_reloads(self):
        self.fx.mission_dir.mkdir(parents=True, exist_ok=True)
        db = self.fx.mission_dir / "db"
        db.mkdir()
        (db / "types.xml").write_text(
            "<types><type name=\"AKM\"><category name=\"weapons\"/></type>"
            "<type name=\"Axe\"/></types>",
            encoding="utf-8",
        )
        extra = self.fx.mission_dir / "extra"
        extra.mkdir()
        (extra / "more.xml").write_text(
            "<types><type name=\"Apple\"/></types>", encoding="utf-8"
        )
        (self.fx.mission_dir / "cfgeconomycore.xml").write_text(
            "<economycore><ce folder=\"extra\">"
            "<file name=\"more.xml\" type=\"types\"/>"
            "</ce></economycore>",
            encoding="utf-8",
        )
        status, data, _ = self.fx.request("GET", "/items")
        self.assertEqual(status, 200)
        self.assertEqual(
            data,
            [
                {"name": "AKM", "category": "weapons"},
                {"name": "Apple", "category": "misc"},
                {"name": "Axe", "category": "misc"},
            ],
        )
        time.sleep(0.02)
        (extra / "more.xml").write_text(
            "<types><type name=\"Pear\"/></types>", encoding="utf-8"
        )
        status, data, _ = self.fx.request("GET", "/items")
        names = [item["name"] for item in data]
        self.assertIn("Pear", names)
        self.assertNotIn("Apple", names)

    def test_command_coordinates_use_known_world_size(self):
        self._write_state()
        status, data, _ = self.fx.request(
            "POST",
            "/command",
            {"type": "teleport", "uid": "uidA=", "x": 1500, "z": 10},
        )
        self.assertEqual(status, 400)
        self.assertEqual(data["code"], "bad_request")
        self.assertEqual(data["params"], {"field": "x"})
        cmd = bridge.validate_command(
            {"type": "teleport", "uid": "uidA=", "x": 1e9, "z": 5},
            None,
        )
        self.assertEqual(cmd["x"], 1e9)
        with self.assertRaises(bridge.ValidationError):
            bridge.validate_command(
                {"type": "teleport", "uid": "uidA=", "x": -1, "z": 5}, None
            )

    def test_world_is_remembered_across_restart(self):
        self._write_state()
        status, data, _ = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertEqual(data["world"], "testworld")
        self.assertEqual(data["worldSize"], 1000.0)
        self.fx.app.state_path.unlink()
        new_app = bridge.BridgeApp(self.fx.env)
        try:
            response = bridge.build_state_response(new_app)
            self.assertEqual(response["world"], "testworld")
            self.assertEqual(response["worldSize"], 1000.0)
            self.assertFalse(response["scriptActive"])
        finally:
            new_app.stop_history()


class OptionalRconTests(unittest.TestCase):
    def setUp(self):
        self.fx = BridgeFixture(rcon_available=False)

    def tearDown(self):
        self.fx.close()

    def test_state_works_and_rcon_reports_unavailable(self):
        state = {
            "seq": 1,
            "world": "testworld",
            "worldSize": 1000.0,
            "hour": 1,
            "minute": 2,
            "players": [
                {
                    "uid": "uidA=",
                    "steam64": "1",
                    "name": "Alice",
                    "x": 1.0,
                    "y": 2.0,
                    "z": 3.0,
                    "dir": 0.0,
                    "health": 100.0,
                    "blood": 5000.0,
                    "alive": 1,
                    "unconscious": 0,
                    "vehicle": 0,
                }
            ],
        }
        self.fx.app.state_path.write_text(json.dumps(state), encoding="utf-8")
        status, data, _ = self.fx.request("GET", "/state")
        self.assertEqual(status, 200)
        self.assertTrue(data["scriptActive"])
        self.assertTrue(data["online"])
        self.assertEqual(len(data["players"]), 1)
        self.assertEqual(data["players"][0]["name"], "Alice")
        self.assertIsNone(data["players"][0]["rconId"])
        self.assertEqual(self.fx.rcon.snapshot_commands(), [])

        for path, body in (
            ("/rcon/kick", {"rconId": 0, "name": "Alice", "reason": "x"}),
            (
                "/rcon/ban",
                {"rconId": 0, "name": "Alice", "minutes": 0, "reason": "x"},
            ),
            ("/rcon/say", {"text": "hello"}),
        ):
            status, data, _ = self.fx.request("POST", path, body)
            self.assertEqual(status, 503)
            self.assertFalse(data["ok"])
            self.assertEqual(data["code"], "rcon_unavailable")
        commands = self.fx.rcon.snapshot_commands()
        self.assertEqual(commands, [])


class LogCompatibilityTests(BridgeTestBase):
    def test_old_log_lines_with_only_message_are_readable(self):
        old = {
            "ts": "2026-01-01T00:00:00+00:00",
            "action": "say",
            "detail": {"text": "hi"},
            "ok": True,
            "message": "Legacy message",
        }
        self.fx.log_file.write_text(json.dumps(old) + "\n", encoding="utf-8")
        status, data, _ = self.fx.request("GET", "/log?limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["message"], "Legacy message")
        self.assertEqual(data[0]["code"], "")
        self.assertEqual(data[0]["params"], {})
        self.assertTrue(data[0]["ok"])


class PacketTest(unittest.TestCase):
    def test_crc_covers_ff_byte(self):
        # Computed independently of the code, verified against a real server
        import struct, zlib
        pkt = bridge.be_encode(b"\x00pw")
        self.assertEqual(pkt, b"BE" + struct.pack("<I", zlib.crc32(b"\xff\x00pw")) + b"\xff\x00pw")
        self.assertEqual(bridge.be_decode(pkt), b"\x00pw")


if __name__ == "__main__":
    unittest.main()
