"""Self-contained unit tests for hachimic-voice-mcp (no GPU or live HachiMic required)."""
from __future__ import annotations

import array
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import audio_out  # noqa: E402
import configure_clients  # noqa: E402
import hachimic_backend as backend  # noqa: E402
import hachimic_mcp  # noqa: E402
import openai_backend  # noqa: E402
import stream_player  # noqa: E402
import system_backend  # noqa: E402
import tts_router  # noqa: E402


class FakePlayer(audio_out.BaseStreamPlayer):
    def __init__(self) -> None:
        self.chunks: list[bytes] = []
        self.aborted = False
        self.drained = False
        self.closed = False

    def write(self, pcm: bytes) -> None:
        self.chunks.append(pcm)

    def abort(self) -> None:
        self.aborted = True

    def drain(self, stop_event: threading.Event | None = None) -> None:
        self.drained = True

    def close(self) -> None:
        self.closed = True


class MockHachiMicServer:
    """Minimal loopback HTTP mock matching HachiMic /api/status, /api/render, /api/stream/*."""

    def __init__(self, app_name: str = "voice-studio", voices: list[dict] | None = None) -> None:
        self.app_name = app_name
        self.voices = voices if voices is not None else [
            {"id": "kimi", "name": "预设音色1-哈基米", "preset": True},
            {"id": "v-explain", "name": "哈基米 · 平稳讲解", "preset": False},
            {"id": "v-roast", "name": "哈基米 · 反转吐槽", "preset": False},
        ]
        self.rendered_jobs: list[dict] = []
        self.cancelled_ids: list[str] = []
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send_json(self, obj: dict, status: int = 200) -> None:
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/api/status":
                    return self._send_json({
                        "app": parent.app_name,
                        "tts": True,
                        "profile": "cuda-06",
                        "platform": "windows",
                        "loaded": True,
                        "cuda_graph": "active",
                        "main_graph": "active",
                        "cuda_preview": True,
                        "voices": parent.voices,
                    })
                if self.path.startswith("/api/stream/"):
                    jid = self.path[len("/api/stream/"):]
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.end_headers()
                    pcm = b"\x00\x01" * 1200  # 50 ms @ 24kHz
                    for _ in range(2):
                        self.wfile.write(
                            (json.dumps({"pcm": base64.b64encode(pcm).decode("ascii")}) + "\n").encode("utf-8")
                        )
                    self.wfile.write(
                        (json.dumps({
                            "id": jid,
                            "state": "done",
                            "error": "",
                            "result": {"delivery": "stream", "duration": 0.1, "name": "mock"},
                        }) + "\n").encode("utf-8")
                    )
                    return
                self.send_error(404)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                if self.path == "/api/render":
                    jid = f"job-{len(parent.rendered_jobs) + 1}"
                    parent.rendered_jobs.append({"id": jid, **body})
                    return self._send_json({"id": jid, "state": "queued"})
                if self.path == "/api/cancel":
                    parent.cancelled_ids.append(str(body.get("id", "")))
                    return self._send_json({})
                self.send_error(404)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class PluginTests(unittest.TestCase):
    def setUp(self) -> None:
        # Clear cached voice list between tests
        with backend._VOICE_CACHE_LOCK:
            backend._VOICE_CACHE.clear()
            backend._VOICE_CACHE_TS = 0.0
            backend._VOICE_CACHE_PORT = 0

    def test_plugin_manifest_and_logo_valid(self) -> None:
        manifest = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], "hachimic-voice")
        logo_rel = manifest.get("logo", "")
        self.assertTrue(logo_rel and (REPO_ROOT / logo_rel).is_file())
        example_cfg = json.loads((REPO_ROOT / "mcp_config.json.example").read_text(encoding="utf-8"))
        self.assertIn("hachimic-voice", example_cfg["mcpServers"])

    def test_pcm_conditioner_eliminates_step_click_and_preserves_smooth(self) -> None:
        cond = audio_out.PCMConditioner()
        # First chunk near zero: untouched
        c1 = array.array("h", [0] * 100 + [1200]).tobytes()
        out1 = cond.process(c1)
        self.assertEqual(len(out1), len(c1))

        # Second chunk jumps from +1200 to -1340 (delta = 2540 >= threshold)
        c2 = array.array("h", [-1340] * 100).tobytes()
        out2_arr = array.array("h")
        out2_arr.frombytes(cond.process(c2))
        self.assertEqual(out2_arr[0], 1200)
        self.assertEqual(out2_arr[audio_out.SEAM_SMOOTH_SAMPLES], -1340)

        # Small smooth delta (<400) stays bit-exact untouched
        c3 = array.array("h", [-1200] * 60).tobytes()
        self.assertEqual(cond.process(c3), c3)

        # Tail ramp + silence pads non-empty output
        tail = cond.tail_bytes(silence_ms=100)
        self.assertGreater(len(tail), 2400 * 2)

    def test_split_for_hachimic_respects_sentence_boundaries(self) -> None:
        long_text = "第一句测试内容。" * 50
        parts = backend.split_for_hachimic(long_text, limit=120)
        self.assertGreater(len(parts), 2)
        for p in parts:
            self.assertLessEqual(len(p), 120)
            self.assertTrue(p.endswith("。"))

    def test_style_resolution_and_stock_fallback(self) -> None:
        srv = MockHachiMicServer()
        try:
            self.assertEqual(backend.resolve_voice("explain", port=srv.port), "v-explain")
            self.assertEqual(backend.resolve_voice("roast", port=srv.port), "v-roast")
            self.assertEqual(backend.resolve_voice("default", port=srv.port), "kimi")
            # Missing 'gentle' style gracefully falls back to 'kimi'
            self.assertEqual(backend.resolve_voice("gentle", port=srv.port), "kimi")
        finally:
            srv.close()

    def test_rejects_unrelated_service_on_same_port(self) -> None:
        srv = MockHachiMicServer(app_name="not-hachimic")
        try:
            res = stream_player.stream_speak_once(
                "你好测试",
                voice="explain",
                port=srv.port,
                player_factory=FakePlayer,
            )
            self.assertEqual(res.get("skipped"), "service_not_hachimic")
            self.assertEqual(len(srv.rendered_jobs), 0)
        finally:
            srv.close()

    def test_stream_speak_once_end_to_end_with_mock_server(self) -> None:
        srv = MockHachiMicServer()
        created: list[FakePlayer] = []

        def make_fake() -> FakePlayer:
            fp = FakePlayer()
            created.append(fp)
            return fp

        try:
            res = stream_player.stream_speak_once(
                "测试流式播放是否正常。",
                voice="roast",
                port=srv.port,
                player_factory=make_fake,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["voice_id"], "v-roast")
            self.assertEqual(res["chunks"], 2)
            self.assertEqual(res["delivery"], "stream")
            self.assertEqual(len(created), 1)
            self.assertTrue(created[0].drained and created[0].closed)
            self.assertTrue(srv.rendered_jobs[0]["temporary"])
            self.assertTrue(srv.rendered_jobs[0]["stream_preview"])
        finally:
            srv.close()

    def test_mcp_stdio_handshake_and_silent_skip_when_stopped(self) -> None:
        # Pick an unused local port so HachiMic appears stopped
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            dead_port = s.getsockname()[1]

        env = {
            **os.environ,
            "VOICE_PORT": str(dead_port),
            "VOICE_HOME": "",
            "TTS_BACKEND": "hachimic",
            "TTS_SYSTEM_FALLBACK": "0",
        }
        proc = subprocess.Popen(
            [sys.executable, "-u", "-X", "utf8", str(SCRIPTS_DIR / "hachimic_mcp.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
        )

        def rpc(method: str, params: dict | None = None, msg_id: int | None = None):
            req = {"jsonrpc": "2.0", "method": method}
            if params is not None:
                req["params"] = params
            if msg_id is not None:
                req["id"] = msg_id
            assert proc.stdin and proc.stdout
            proc.stdin.write((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
            if msg_id is None:
                return None
            return json.loads(proc.stdout.readline().decode("utf-8"))

        try:
            init = rpc("initialize", {"protocolVersion": "2024-11-05"}, msg_id=1)
            self.assertEqual(init["result"]["serverInfo"]["name"], "hachimic-voice")
            self.assertEqual(init["result"]["serverInfo"]["version"], hachimic_mcp.SERVER_VERSION)
            self.assertIn("hachimic_speak", init["result"].get("instructions", ""))
            rpc("notifications/initialized")
            tools = rpc("tools/list", {}, msg_id=2)["result"]["tools"]
            self.assertEqual([t["name"] for t in tools], ["hachimic_speak", "hachimic_stop", "hachimic_status"])

            speak = rpc("tools/call", {"name": "hachimic_speak", "arguments": {"text": "你好", "style": "explain"}}, msg_id=3)
            payload = json.loads(speak["result"]["content"][0]["text"])
            self.assertEqual(payload, {"status": "skipped", "reason": "service_not_running"})

            st = rpc("tools/call", {"name": "hachimic_status", "arguments": {}}, msg_id=4)
            st_data = json.loads(st["result"]["content"][0]["text"])
            self.assertFalse(st_data["running"])
        finally:
            if proc.stdin:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)

    def test_openai_compatible_streaming_pcm_and_router(self) -> None:
        captured: list[dict] = []

        class MockOpenAIHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                captured.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                pcm = b"\x00\x02" * 2400  # 100 ms @ 24kHz
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(pcm)))
                self.end_headers()
                self.wfile.write(pcm)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), MockOpenAIHandler)
        oai_port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            dead_hachi_port = s.getsockname()[1]

        old_env = {k: os.environ.get(k) for k in ("TTS_BACKEND", "TTS_SYSTEM_FALLBACK", "TTS_OPENAI_BASE_URL", "TTS_OPENAI_API_KEY", "TTS_OPENAI_MODEL", "TTS_OPENAI_VOICE")}
        try:
            os.environ["TTS_BACKEND"] = "auto"
            os.environ["TTS_SYSTEM_FALLBACK"] = "0"
            os.environ["TTS_OPENAI_BASE_URL"] = f"http://127.0.0.1:{oai_port}/v1"
            os.environ["TTS_OPENAI_API_KEY"] = "test-key"
            os.environ["TTS_OPENAI_MODEL"] = "gpt-4o-mini-tts"
            os.environ["TTS_OPENAI_VOICE"] = "coral"

            # auto falls through dead HachiMic -> OpenAI-compatible
            self.assertEqual(tts_router.resolve_backend(port=dead_hachi_port), "openai")
            created: list[FakePlayer] = []
            res = tts_router.speak_once(
                "测试 OpenAI 兼容流式接口。",
                style="roast",
                port=dead_hachi_port,
                player_factory=lambda: (created.append(FakePlayer()) or created[-1]),
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["backend"], "openai")
            self.assertEqual(len(created), 1)
            self.assertTrue(created[0].drained and created[0].closed)
            self.assertEqual(captured[0]["path"], "/v1/audio/speech")
            self.assertEqual(captured[0]["auth"], "Bearer test-key")
            self.assertEqual(captured[0]["body"]["response_format"], "pcm")
            self.assertEqual(captured[0]["body"]["voice"], "coral")
            self.assertIn("instructions", captured[0]["body"])

            # Strict hachimic mode silently skips when HachiMic is stopped (gaming safety)
            os.environ["TTS_BACKEND"] = "hachimic"
            self.assertIsNone(tts_router.resolve_backend(port=dead_hachi_port))
            skipped = tts_router.speak_once("静音测试", port=dead_hachi_port)
            self.assertEqual(skipped.get("skipped"), "no_active_backend")
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            srv.shutdown()
            srv.server_close()

    def test_system_backend_and_auto_fallback_toggle(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            dead_port = s.getsockname()[1]

        old_env = {k: os.environ.get(k) for k in ("TTS_BACKEND", "TTS_SYSTEM_FALLBACK", "TTS_OPENAI_BASE_URL", "TTS_OPENAI_API_KEY", "OPENAI_API_KEY")}
        try:
            for k in ("TTS_OPENAI_BASE_URL", "TTS_OPENAI_API_KEY", "OPENAI_API_KEY"):
                os.environ.pop(k, None)
            os.environ["TTS_BACKEND"] = "auto"
            os.environ["TTS_SYSTEM_FALLBACK"] = "0"
            self.assertIsNone(tts_router.resolve_backend(port=dead_port))

            os.environ["TTS_SYSTEM_FALLBACK"] = "1"
            expected = "system" if system_backend.is_available() else None
            self.assertEqual(tts_router.resolve_backend(port=dead_port), expected)
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_codex_toml_and_agents_md_idempotent_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            codex_home = Path(td) / "codex_home"
            codex_home.mkdir(parents=True)
            cfg_path = codex_home / "config.toml"
            original_toml = (
                '# User Codex settings\n'
                'model = "gpt-5"\n\n'
                '[model_providers.custom]\n'
                'name = "Custom"\n\n'
                '[mcp_servers.other]\n'
                'command = "npx"\n'
                'args = ["-y", "@example/server"]\n'
            )
            cfg_path.write_text(original_toml, encoding="utf-8")
            agents_path = codex_home / "AGENTS.md"
            agents_path.write_text("# My Personal Codex Notes\nKeep answers concise.\n", encoding="utf-8")

            env_map = {
                "TTS_BACKEND": "auto",
                "TTS_SYSTEM_FALLBACK": "1",
                "VOICE_PORT": "8794",
                "NO_PROXY": "127.0.0.1,localhost",
            }
            py_exe = r"C:\Tools\Python 3.12\python.exe"
            mcp_path = r"C:\Users\demo\.hachimic-voice\scripts\hachimic_mcp.py"

            configure_clients.install_codex(
                codex_home=codex_home,
                python_exe=py_exe,
                mcp_script=mcp_path,
                env_map=env_map,
                repo_root=REPO_ROOT,
            )
            first_toml = cfg_path.read_text(encoding="utf-8")
            first_agents = agents_path.read_text(encoding="utf-8")

            # Re-running install must be strictly idempotent
            configure_clients.install_codex(
                codex_home=codex_home,
                python_exe=py_exe,
                mcp_script=mcp_path,
                env_map=env_map,
                repo_root=REPO_ROOT,
            )
            self.assertEqual(cfg_path.read_text(encoding="utf-8"), first_toml)
            self.assertEqual(agents_path.read_text(encoding="utf-8"), first_agents)

            if tomllib is not None:
                parsed = tomllib.loads(first_toml)
                self.assertEqual(parsed["model"], "gpt-5")
                self.assertEqual(parsed["mcp_servers"]["other"]["command"], "npx")
                hv = parsed["mcp_servers"]["hachimic-voice"]
                self.assertEqual(hv["command"], py_exe)
                self.assertEqual(hv["args"][-1], mcp_path)
                self.assertEqual(hv["env"]["VOICE_PORT"], "8794")

            self.assertIn("# User Codex settings", first_toml)
            self.assertIn("# My Personal Codex Notes", first_agents)
            self.assertIn(configure_clients.BEGIN_MARKER, first_agents)

            # Uninstall must remove only hachimic-voice entries and keep all user config
            res = configure_clients.uninstall_codex(codex_home=codex_home)
            self.assertTrue(res["removed_config_entry"])
            self.assertTrue(res["removed_agents_block"])

            after_toml = cfg_path.read_text(encoding="utf-8")
            self.assertNotIn("hachimic-voice", after_toml)
            self.assertIn("# User Codex settings", after_toml)
            if tomllib is not None:
                parsed_after = tomllib.loads(after_toml)
                self.assertEqual(parsed_after["mcp_servers"]["other"]["command"], "npx")
                self.assertNotIn("hachimic-voice", parsed_after["mcp_servers"])

            after_agents = agents_path.read_text(encoding="utf-8")
            self.assertIn("# My Personal Codex Notes", after_agents)
            self.assertNotIn(configure_clients.BEGIN_MARKER, after_agents)

    def test_dsh_bundle_agents_md_and_skill_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            dsh_home = Path(td) / "dsh_home"
            bundle_dir = Path(td) / "runtime" / "dsh-bundle"
            dsh_home.mkdir(parents=True)
            (dsh_home / "AGENTS.md").write_text("# Existing DSH Rule\n", encoding="utf-8")

            env_map = {
                "TTS_BACKEND": "openai",
                "TTS_SYSTEM_FALLBACK": "0",
                "VOICE_PORT": "8794",
                "TTS_OPENAI_BASE_URL": "https://api.openai.com/v1",
                "NO_PROXY": "127.0.0.1,localhost",
            }
            res = configure_clients.install_dsh(
                dsh_home=dsh_home,
                bundle_dir=bundle_dir,
                python_exe="/usr/bin/python3",
                mcp_script="/opt/hachimic's/scripts/hachimic_mcp.py",
                env_map=env_map,
                repo_root=REPO_ROOT,
            )
            self.assertEqual(res["target"], "dsh")

            pkg = json.loads((bundle_dir / "package.json").read_text(encoding="utf-8"))
            self.assertEqual(pkg["name"], configure_clients.DSH_BUNDLE_NAME)
            self.assertEqual(pkg["dsh"]["bundle"]["patch"], "./cordis.patch.yml")
            self.assertTrue((bundle_dir / "icon.svg").is_file())
            self.assertTrue((bundle_dir / "locale" / "en.json").is_file())
            self.assertTrue((bundle_dir / "locale" / "zh.json").is_file())

            patch_text = (bundle_dir / "cordis.patch.yml").read_text(encoding="utf-8")
            self.assertIn("@deepseek-ai/dsh-mcp-client", patch_text)
            self.assertIn("serverName: hachimic_voice", patch_text)
            self.assertIn("transport: stdio", patch_text)
            # Single quote escaping in YAML scalar
            self.assertIn("'/opt/hachimic''s/scripts/hachimic_mcp.py'", patch_text)
            # OpenAI backend emits !!js passthrough because DSH scrubs *KEY env vars
            self.assertIn("TTS_OPENAI_API_KEY: !!js", patch_text)

            skill_md = dsh_home / "skills" / "hachimic-voice" / "SKILL.md"
            self.assertTrue(skill_md.is_file())
            self.assertIn("name: hachimic-voice", skill_md.read_text(encoding="utf-8"))

            agents_text = (dsh_home / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("# Existing DSH Rule", agents_text)
            self.assertIn(configure_clients.BEGIN_MARKER, agents_text)

            un = configure_clients.uninstall_dsh(dsh_home=dsh_home, bundle_dir=bundle_dir)
            self.assertTrue(un["removed_agents_block"])
            self.assertTrue(un["removed_skill"])
            self.assertTrue(un["removed_bundle_dir"])
            self.assertFalse(bundle_dir.exists())
            self.assertFalse(skill_md.exists())
            self.assertEqual((dsh_home / "AGENTS.md").read_text(encoding="utf-8"), "# Existing DSH Rule\n")


if __name__ == "__main__":
    unittest.main()
