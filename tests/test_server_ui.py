"""Comprehensive REST, WebSocket, Static UI, and CLI/Desktop tests for MakhosArena."""

from __future__ import annotations

import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import aiohttp

from makhos_arena.cli import build_parser
from makhos_arena.desktop import find_app_browser
from makhos_arena.server import UI_DIR, ArenaServer

SAMPLE_TWO_GAME_PGN = """[Event "Unit Test Match"]
[Site "MakhosArena"]
[Date "2026.12.15"]
[Round "1.1"]
[Black "AlphaEngine"]
[White "BetaEngine"]
[Result "1-0"]
[GameType "Thai Makhos"]
[RulesProfile "project"]

1. 25-22 6-10 2. 22-18 10-14 1-0

[Event "Unit Test Match"]
[Site "MakhosArena"]
[Date "2026.12.15"]
[Round "1.2"]
[Black "BetaEngine"]
[White "AlphaEngine"]
[Result "1/2-1/2"]
[GameType "Thai Makhos"]
[RulesProfile "project"]

1. 26-22 7-11 2. 22-18 11-15 1/2-1/2
"""

ILLEGAL_PGN = """[Event "Bad Game"]
[Black "A"]
[White "B"]
[Result "*"]

1. 25-1 6-10 *
"""


class TestArenaServerAndUI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="makhos_arena_test_")
        self.server = ArenaServer(host="127.0.0.1", port=0, data_dir=self._tmp.name)
        self.base_url = await self.server.start()
        self.client = aiohttp.ClientSession(base_url=self.base_url)

    async def asyncTearDown(self) -> None:
        await self.client.close()
        await self.server.stop()
        self._tmp.cleanup()

    async def test_static_ui_assets_and_offline_guarantee(self) -> None:
        async with self.client.get("/") as resp:
            self.assertEqual(resp.status, 200)
            html = await resp.text()
            for ws_id in ("ws-play", "ws-tournament", "ws-database", "ws-engines", "ws-editor"):
                self.assertIn(f'id="{ws_id}"', html)
            # Zero external CDNs
            self.assertNotIn("https://", html)
            self.assertNotIn("http://", html)

        for asset in ("/styles.css", "/i18n.js", "/board.js", "/charts.js", "/app.js"):
            async with self.client.get(asset) as resp:
                self.assertEqual(resp.status, 200, f"failed to serve {asset}")
                body = await resp.text()
                self.assertGreater(len(body), 500)

    async def test_health_settings_and_overrides_persistence(self) -> None:
        async with self.client.get("/api/health") as resp:
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertTrue(data["ok"])
            self.assertEqual(data["service"], "MakhosArena")

        async with self.client.put(
            "/api/settings",
            json={"ui_theme": "light", "board_theme": "emerald", "language": "en", "sounds": False},
        ) as resp:
            self.assertEqual(resp.status, 200)
            s = (await resp.json())["settings"]
            self.assertEqual(s["theme"], "light")
            self.assertEqual(s["ui_theme"], "light")
            self.assertEqual(s["board_theme"], "emerald")
            self.assertEqual(s["language"], "en")
            self.assertFalse(s["sounds"])

        async with self.client.put(
            "/api/overrides",
            json={"hash_mb": 128, "threads": 2, "own_book": True, "isa_tier": "avx2"},
        ) as resp:
            self.assertEqual(resp.status, 200)
            ov = (await resp.json())["overrides"]
            self.assertEqual(ov["hash_mb"], 128)
            self.assertEqual(ov["threads"], 2)
            self.assertTrue(ov["own_book"])
            self.assertEqual(ov["isa_tier"], "avx2")

    async def test_game_lifecycle_and_board_editor(self) -> None:
        # New game
        async with self.client.post(
            "/api/game/new",
            json={"rules_profile": "project", "black_name": "TesterB", "white_name": "TesterW"},
        ) as resp:
            self.assertEqual(resp.status, 200)
            st = await resp.json()
            self.assertEqual(st["turn"], "black")
            self.assertEqual(len(st["legal_moves"]), 7)
            first_move = st["legal_moves"][0]

        # Legal move
        async with self.client.post("/api/game/move", json={"notation": first_move["notation"]}) as resp:
            self.assertEqual(resp.status, 200)
            st = await resp.json()
            self.assertEqual(st["ply"], 1)
            self.assertEqual(st["turn"], "red")

        # Illegal move -> 400
        async with self.client.post("/api/game/move", json={"notation": "1-32"}) as resp:
            self.assertEqual(resp.status, 400)

        # Export PGN & Save Game
        async with self.client.post("/api/game/export-pgn", json={}) as resp:
            self.assertEqual(resp.status, 200)
            pgn = (await resp.json())["pgn"]
            self.assertIn('[Black "TesterB"]', pgn)
            self.assertIn(first_move["notation"], pgn)

        async with self.client.post("/api/game/save", json={}) as resp:
            self.assertEqual(resp.status, 200)
            saved = await resp.json()
            self.assertTrue(saved["saved"])
            self.assertTrue(Path(saved["path"]).is_file())

        # Undo -> back to ply 0
        async with self.client.post("/api/game/undo", json={"steps": 1}) as resp:
            self.assertEqual(resp.status, 200)
            st = await resp.json()
            self.assertEqual(st["ply"], 0)
            self.assertEqual(st["turn"], "black")

        # Resign & Adjudicate
        async with self.client.post("/api/game/resign", json={"side": "black"}) as resp:
            self.assertEqual(resp.status, 200)
            st = await resp.json()
            self.assertTrue(st["terminal"])
            self.assertEqual(st["result"], "0-1")

        async with self.client.post("/api/game/adjudicate", json={"result": "1/2-1/2"}) as resp:
            self.assertEqual(resp.status, 200)
            st = await resp.json()
            self.assertEqual(st["result"], "1/2-1/2")

        # Board Editor validate
        board = [0] * 32
        board[0] = 1   # RED_MAN
        board[31] = 2  # BLACK_MAN
        async with self.client.post(
            "/api/editor/validate", json={"board": board, "turn": "black", "reversible_plies": 4}
        ) as resp:
            self.assertEqual(resp.status, 200)
            ed = await resp.json()
            self.assertTrue(ed["valid"])
            self.assertGreater(ed["legal_count"], 0)
            self.assertTrue(ed["fen"].startswith("B:"))

    async def test_pgn_database_parse_open_filter_and_reject_illegal(self) -> None:
        async with self.client.post("/api/pgn/parse", json={"pgn": SAMPLE_TWO_GAME_PGN}) as resp:
            self.assertEqual(resp.status, 200)
            data = await resp.json()
            self.assertEqual(data["count"], 2)
            self.assertEqual(data["summary"]["total_games"], 2)
            self.assertEqual(data["summary"]["standings"][0]["player"], "AlphaEngine")
            self.assertEqual(data["summary"]["standings"][0]["points"], 1.5)

        async with self.client.post("/api/pgn/parse", json={"pgn": ILLEGAL_PGN}) as resp:
            self.assertEqual(resp.status, 400)

        async with self.client.post("/api/pgn/filter", json={"pgn": SAMPLE_TWO_GAME_PGN, "result": "1-0"}) as resp:
            self.assertEqual(resp.status, 200)
            f = await resp.json()
            self.assertEqual(f["count"], 1)

        async with self.client.post("/api/pgn/open", json={"pgn": SAMPLE_TWO_GAME_PGN, "index": 1}) as resp:
            self.assertEqual(resp.status, 200)
            opened = await resp.json()
            self.assertEqual(opened["black_name"], "BetaEngine")
            self.assertEqual(opened["ply"], 4)
            self.assertEqual(opened["result"], "1/2-1/2")

        async with self.client.get("/api/pgn/local-files") as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("files", await resp.json())

    async def test_engine_crud_and_tournament_api(self) -> None:
        # Register 2 engines
        for name in ("MockOne", "MockTwo"):
            async with self.client.post(
                "/api/engines",
                json={"name": name, "protocol": "uci", "command": "python", "args": ["-V"]},
            ) as resp:
                self.assertEqual(resp.status, 201)

        async with self.client.get("/api/engines") as resp:
            self.assertEqual(resp.status, 200)
            engines = (await resp.json())["engines"]
            self.assertEqual(len(engines), 2)
            ids = [e["id"] for e in engines]

        # Update options on first engine
        async with self.client.put(
            f"/api/engines/{ids[0]}", json={"options": {"Hash": 32, "Threads": 1}}
        ) as resp:
            self.assertEqual(resp.status, 200)
            eng = (await resp.json())["engine"]
            self.assertEqual(eng["options"]["Hash"], 32)

        # Create tournament (auto_start=False so test stays deterministic & zero CPU)
        async with self.client.post(
            "/api/tournaments",
            json={
                "name": "API Smoke Gauntlet",
                "format": "gauntlet",
                "hero_engine_id": ids[0],
                "engine_ids": ids,
                "pairs": 2,
                "workers": 1,
                "movetime_ms": 50,
                "auto_start": False,
            },
        ) as resp:
            self.assertEqual(resp.status, 201)
            t = await resp.json()
            tid = t["id"]
            self.assertEqual(t["total_games"], 4)

        async with self.client.get("/api/tournaments") as resp:
            self.assertEqual(resp.status, 200)
            items = (await resp.json())["tournaments"]
            self.assertTrue(any(item["id"] == tid for item in items))

        for fmt in ("pgn", "md", "html", "csv"):
            async with self.client.get(f"/api/tournaments/{tid}/export?fmt={fmt}") as resp:
                self.assertEqual(resp.status, 200, f"export {fmt} failed")

        # Delete engines
        for eid in ids:
            async with self.client.delete(f"/api/engines/{eid}") as resp:
                self.assertEqual(resp.status, 200)

    async def test_websocket_handshake_ping_and_broadcast(self) -> None:
        async with self.client.ws_connect("/ws") as ws:
            hello = await ws.receive_json(timeout=2.0)
            self.assertEqual(hello["type"], "hello")

            await ws.send_json({"type": "ping"})
            pong = await ws.receive_json(timeout=2.0)
            self.assertEqual(pong["type"], "pong")

            self.server._broadcast_threadsafe({"type": "analysis_info", "slot": 1, "depth": 8, "score_text": "+0.45"})
            ev = await ws.receive_json(timeout=2.0)
            self.assertEqual(ev["type"], "analysis_info")
            self.assertEqual(ev["depth"], 8)

    async def test_phase2_security_version_console_annotate_stop_overrides_and_editor(self) -> None:
        import sys
        import textwrap
        import tomllib
        import makhos_arena

        # 1. Version 0.2.2 parity across __version__, pyproject.toml, /api/health, and WS hello
        pyproject = tomllib.loads((Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(makhos_arena.__version__, "0.2.2")
        self.assertEqual(pyproject["project"]["version"], "0.2.2")
        async with self.client.get("/api/health") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual((await resp.json())["version"], "0.2.2")
        async with self.client.ws_connect("/ws") as ws:
            hello = await ws.receive_json(timeout=2.0)
            self.assertEqual(hello["version"], "0.2.2")

        # 2. Foreign Origin on mutating /api/* -> 403; GET unaffected; malformed JSON -> 400
        async with self.client.post(
            "/api/game/new",
            json={"rules_profile": "project"},
            headers={"Origin": "http://evil.example"},
        ) as resp:
            self.assertEqual(resp.status, 403)
        async with self.client.get("/api/health", headers={"Origin": "http://evil.example"}) as resp:
            self.assertEqual(resp.status, 200)
        async with self.client.post(
            "/api/game/new",
            data="{not-valid-json",
            headers={"Content-Type": "application/json"},
        ) as resp:
            self.assertEqual(resp.status, 400)

        # 3. /api/pgn/load-local path traversal / outside allowed roots -> 403
        outside_file = Path(self._tmp.name) / "secret.pgn"
        outside_file.write_text('[Event "X"]\n[Result "*"]\n\n*\n', encoding="utf-8")
        async with self.client.post("/api/pgn/load-local", json={"path": str(outside_file)}) as resp:
            self.assertEqual(resp.status, 403)
        async with self.client.post("/api/pgn/load-local", json={"path": "../../pyproject.toml"}) as resp:
            self.assertEqual(resp.status, 403)

        # 4. /api/game/new with reversible_plies + POST /api/game/annotate-move persistence
        async with self.client.post(
            "/api/game/new",
            json={"rules_profile": "project", "fen": "B:BM25,26:RM6,7", "reversible_plies": 5},
        ) as resp:
            self.assertEqual(resp.status, 200)
            st = await resp.json()
            self.assertEqual(st["reversible_plies"], 5)
            mv = st["legal_moves"][0]["notation"]
        async with self.client.post("/api/game/move", json={"notation": mv}) as resp:
            self.assertEqual(resp.status, 200)
        async with self.client.post(
            "/api/game/annotate-move", json={"ply": 1, "comment": "Key push", "nag": "!"}
        ) as resp:
            self.assertEqual(resp.status, 200)
            ann = await resp.json()
            self.assertEqual(ann["moves"][0]["comment"], "Key push")
            self.assertEqual(ann["moves"][0]["nag"], "!")
        async with self.client.post("/api/game/export-pgn", json={}) as resp:
            self.assertEqual(resp.status, 200)
            pgn = (await resp.json())["pgn"]
            self.assertIn("Key push", pgn)

        # 5. /api/tournaments/{tid}/stop invalid tid -> 404
        async with self.client.post("/api/tournaments/nonexistent-tid-999/stop", json={}) as resp:
            self.assertEqual(resp.status, 404)

        # 6. PUT /api/overrides explicit enabled=false disables after enabling
        async with self.client.put("/api/overrides", json={"enabled": True, "threads": 4}) as resp:
            self.assertEqual(resp.status, 200)
            self.assertTrue((await resp.json())["overrides"]["enabled"])
        async with self.client.put("/api/overrides", json={"enabled": False}) as resp:
            self.assertEqual(resp.status, 200)
            self.assertFalse((await resp.json())["overrides"]["enabled"])

        # 7. /api/editor/validate rejects 0-legal board and bad reversible_plies
        blocked_board = [0] * 32
        blocked_board[28] = 2  # BLACK_MAN at (7,0)
        blocked_board[24] = 1  # RED_MAN at (6,1)
        blocked_board[21] = 1  # RED_MAN at (5,2) -> blocks diagonal jump too
        async with self.client.post(
            "/api/editor/validate", json={"board": blocked_board, "turn": "black"}
        ) as resp:
            self.assertEqual(resp.status, 200)
            self.assertFalse((await resp.json())["valid"])
        async with self.client.post(
            "/api/editor/validate", json={"board": blocked_board, "turn": "black", "reversible_plies": "bad"}
        ) as resp:
            self.assertEqual(resp.status, 400)

        # 8. PUT /api/engines/{id} replace_options + /console & /raw (meta["id"] + seq)
        mock_script = Path(self._tmp.name) / "srv_mock_uci.py"
        mock_script.write_text(
            textwrap.dedent(
                """
                import sys
                for raw in sys.stdin:
                    cmd = raw.strip()
                    if cmd == "uci":
                        print("id name SrvMock", flush=True)
                        print("uciok", flush=True)
                    elif cmd == "isready":
                        print("readyok", flush=True)
                    elif cmd == "pingtest":
                        print("pongtest 123", flush=True)
                    elif cmd == "quit":
                        break
                """
            ),
            encoding="utf-8",
        )
        async with self.client.post(
            "/api/engines",
            json={
                "name": "SrvMock",
                "protocol": "uci",
                "command": sys.executable,
                "args": ["-B", str(mock_script)],
                "options": {"Hash": 64, "Threads": 2},
            },
        ) as resp:
            self.assertEqual(resp.status, 201)
            eid = (await resp.json())["engine"]["id"]

        async with self.client.put(
            f"/api/engines/{eid}",
            json={"options": {"Hash": 128}, "replace_options": True},
        ) as resp:
            self.assertEqual(resp.status, 200)
            opts = (await resp.json())["engine"]["options"]
            self.assertEqual(opts, {"Hash": 128})

        async with self.client.post(f"/api/engines/{eid}/raw", json={"command": "pingtest"}) as resp:
            self.assertEqual(resp.status, 200)
            raw_res = await resp.json()
            self.assertTrue(raw_res["ok"])
            self.assertTrue(any("pongtest 123" in ln for ln in raw_res["lines"]))

        async with self.client.get(f"/api/engines/{eid}/console") as resp:
            self.assertEqual(resp.status, 200)
            cons = await resp.json()
            self.assertEqual(cons["engine_id"], eid)
            logs = cons["logs"]
            self.assertGreater(len(logs), 0)
            seqs = [e["seq"] for e in logs]
            self.assertEqual(seqs, sorted(seqs))


class TestCliDesktopAndJsSyntax(unittest.TestCase):
    def test_cli_parser_defaults(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--headless", "--port", "8765"])
        self.assertTrue(args.headless)
        self.assertEqual(args.port, 8765)
        self.assertEqual(args.host, "127.0.0.1")

    def test_find_app_browser_returns_none_or_existing_path(self) -> None:
        found = find_app_browser()
        if found is not None:
            self.assertTrue(Path(found).is_file())

    def test_all_ui_js_files_pass_node_syntax_check(self) -> None:
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        for js_file in sorted(UI_DIR.glob("*.js")):
            proc = subprocess.run(
                [node, "--check", str(js_file)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, f"node --check failed on {js_file.name}: {proc.stderr}")


if __name__ == "__main__":
    unittest.main()
