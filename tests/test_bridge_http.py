"""Offline tests for abaqus_http_bridge 1.4.0 (no Abaqus, no real CAE).

Starts the bridge's HTTP layer on an ephemeral loopback port inside this
process and drives it over real HTTP. Covers the 1.4.0 additions: token
default/generation, guard (Host/Origin/Content-Type), chunked/cross-type 400s,
OPTIONS, serialization_error, dedent, /last and /result cache.
"""
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)          # repo root: tests/ sits next to plugin/
PLUGIN = os.path.join(ROOT, "plugin", "abaqus_http_bridge.py")
if not os.path.exists(PLUGIN):        # also runnable from a checkout root elsewhere
    PLUGIN = os.path.join(ROOT, "repo", "plugin", "abaqus_http_bridge.py")


def load_module(state_dir):
    os.environ["ABAQUS_HTTP_STATE_DIR"] = state_dir
    spec = importlib.util.spec_from_file_location("abq_bridge_under_test", PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


STATE = tempfile.mkdtemp(prefix="abqbridge_test_")
M = load_module(STATE)


class Client(object):
    def __init__(self, port):
        self.port = port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(self, method, path, body=None, headers=None, timeout=4, raw_body=None):
        data = raw_body if raw_body is not None else (
            json.dumps(body).encode("utf-8") if body is not None else None)
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path),
                                     data=data, method=method)
        hdrs = {"Content-Type": "application/json"} if data is not None else {}
        hdrs.update(headers or {})
        for k, v in hdrs.items():
            req.add_header(k, v)
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(raw)
            except Exception:
                return exc.code, raw


def attach_pump(mod):
    """Pump mod._SERVER from a daemon thread (what the GUI timer does in CAE)."""
    server = mod._SERVER
    stop = threading.Event()

    def pump():
        while not stop.is_set() and mod._SERVER is not None:
            try:
                server.handle_request()
            except Exception:
                time.sleep(0.01)
    threading.Thread(target=pump, daemon=True).start()
    return stop


def start_server(mod, port=0):
    """Bind the handler and pump it from a daemon thread, like the GUI timer does.

    Outside Abaqus nothing calls mcp_serve_slice(), so the test supplies the
    pump: one request per tick, the server timeout bounds each slice.
    """
    handler = mod._make_handler()
    from http.server import HTTPServer
    server = HTTPServer(("127.0.0.1", port), handler)
    server.timeout = 0.02
    mod._SERVER = server
    mod._BOUND_PORT = server.server_address[1]
    mod._START_TIME = time.time()
    mod._STOP_REQUESTED = False
    mod._PROCESSED = 0
    mod._MODE = "listener-only (GUI timer pumps)"
    mod._publish_state(True)
    stop = threading.Event()

    def pump():
        while not stop.is_set() and mod._SERVER is not None:
            try:
                server.handle_request()
            except Exception:
                time.sleep(0.01)
    t = threading.Thread(target=pump, daemon=True)
    t.start()
    server._test_stop = stop
    return server


class BridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state_dir = tempfile.mkdtemp(prefix="abqbridge_state_")
        cls.mod = load_module(cls.state_dir)
        cls.mod.CONFIGURED_TOKEN = "test-token-123"
        cls.mod.TOKEN = "test-token-123"
        cls.mod.GUARD = True
        cls.mod.HOST = "127.0.0.1"
        cls.server = start_server(cls.mod)
        cls.c = Client(cls.server.server_address[1])
        cls.hdr = {"X-Bridge-Token": "test-token-123"}

    @classmethod
    def tearDownClass(cls):
        try:
            cls.server._test_stop.set()
        except Exception:
            pass
        try:
            cls.server.server_close()
        except Exception:
            pass

    def test_health_open_and_no_pid(self):
        status, body = self.c.call("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertFalse(body["touches_abaqus"])
        self.assertNotIn("pid", body)          # 1.4.0: pid only when authorized
        status, body = self.c.call("GET", "/health", headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertIn("pid", body)

    def test_status_requires_token(self):
        status, body = self.c.call("GET", "/status")
        self.assertEqual(status, 401)
        status, body = self.c.call("GET", "/status", headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertIn("bridge", body)
        self.assertTrue(body["bridge"]["requires_token"])
        self.assertFalse(body["bridge"]["unauthenticated"])

    def test_execute_and_seq_and_last(self):
        status, body = self.c.call("POST", "/execute",
                                   {"code": "result = 6*7", "id": "req-a"}, headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "req-a")
        self.assertIsInstance(body["seq"], int)
        self.assertEqual(body["result"]["return_value"], 42)
        self.assertTrue(body["result"]["has_result"])
        seq = body["seq"]

        status, last = self.c.call("GET", "/last", headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertEqual(last["result"]["seq"], seq)
        self.assertEqual(last["result"]["id"], "req-a")
        self.assertIn("elapsed_s", last["result"])

        status, one = self.c.call("GET", "/result?seq=%d" % seq, headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertEqual(one["result"]["result"]["return_value"], 42)

        status, byid = self.c.call("GET", "/result?id=req-a", headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertEqual(byid["result"]["seq"], seq)

        status, missing = self.c.call("GET", "/result?seq=999999", headers=self.hdr)
        self.assertEqual(status, 404)

    def test_result_cleared_between_calls(self):
        self.c.call("POST", "/execute", {"code": "result = 1"}, headers=self.hdr)
        status, body = self.c.call("POST", "/execute", {"code": "x = 2"}, headers=self.hdr)
        self.assertIsNone(body["result"]["return_value"])
        self.assertFalse(body["result"]["has_result"])

    def test_stdout_and_dedent(self):
        status, body = self.c.call("POST", "/execute",
                                   {"code": "\n    print('hi')\n    result = 5\n"}, headers=self.hdr)
        self.assertTrue(body["result"]["ok"], body)
        self.assertEqual(body["result"]["return_value"], 5)
        self.assertEqual(body["result"]["stdout"], "hi\n")
        # Only a COMMON leading indent is removed (textwrap.dedent); a block
        # whose first line is flush-left stays an IndentationError, as Python
        # would say for a pasted fragment that is not uniformly indented.
        status, body = self.c.call("POST", "/execute",
                                   {"code": "print('hi')\n    result = 5\n"}, headers=self.hdr)
        self.assertEqual(body["result"]["error_type"], "builtins.IndentationError")

    def test_kernel_error_recovery(self):
        status, body = self.c.call("POST", "/execute",
                                   {"code": "raise KeyError('NoSuchModel')"}, headers=self.hdr)
        self.assertEqual(status, 200)
        r = body["result"]
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_type"], "builtins.KeyError")
        self.assertIn("code_excerpt", r)
        self.assertIn("traceback_tail", r)

    def test_unserializable_result_is_200_with_flag(self):
        status, body = self.c.call("POST", "/execute",
                                   {"code": "result = {(1,2): 'a'}"}, headers=self.hdr)
        self.assertEqual(status, 200)
        r = body["result"]
        self.assertTrue(r["ok"])
        self.assertIsNone(r["return_value"])
        self.assertIn("serialization_error", r)
        self.assertIn("return_value_repr", r)
        status, body = self.c.call("POST", "/execute",
                                   {"code": "a=[]\na.append(a)\nresult=a"}, headers=self.hdr)
        self.assertEqual(status, 200)
        self.assertIn("serialization_error", body["result"])

    def test_guard_host_origin_content_type(self):
        # browser-style cross-site simple POST: text/plain
        status, body = self.c.call("POST", "/execute", raw_body=b'{"code": "result=1"}',
                                   headers=dict(self.hdr, **{"Content-Type": "text/plain"}))
        self.assertEqual(status, 400)
        # Origin from elsewhere
        status, body = self.c.call("POST", "/execute", {"code": "result=1"},
                                   headers=dict(self.hdr, **{"Origin": "http://evil.example"}))
        self.assertEqual(status, 403)
        # DNS rebinding Host
        status, body = self.c.call("POST", "/execute", {"code": "result=1"},
                                   headers=dict(self.hdr, **{"Host": "evil.example:49321"}))
        self.assertEqual(status, 403)
        # loopback origin + correct content type is fine
        status, body = self.c.call("POST", "/execute", {"code": "result=1"},
                                   headers=dict(self.hdr, **{"Origin": "http://127.0.0.1:49321"}))
        self.assertEqual(status, 200)

    def test_non_object_json_and_chunked(self):
        status, body = self.c.call("POST", "/execute", raw_body=b"[1,2]",
                                   headers=self.hdr)
        self.assertEqual(status, 400)
        self.assertIn("object", body["error"])
        status, body = self.c.call("POST", "/execute", {"code": "result=1"},
                                   headers=dict(self.hdr, **{"Transfer-Encoding": "chunked"}))
        self.assertEqual(status, 400)
        self.assertIn("Transfer-Encoding", body["error"])

    def test_options_and_unknown(self):
        status, body = self.c.call("OPTIONS", "/execute", headers={"Origin": "http://x"})
        self.assertEqual(status, 405)
        self.assertEqual(body["ok"], False)
        status, body = self.c.call("GET", "/nope", headers=self.hdr)
        self.assertEqual(status, 404)

    def test_bad_bodies(self):
        status, body = self.c.call("POST", "/execute", {"code": ""}, headers=self.hdr)
        self.assertEqual(status, 400)
        status, body = self.c.call("POST", "/execute", {"code": "1", "timeout": "abc"},
                                   headers=self.hdr)
        self.assertEqual(status, 400)

    def test_auto_token_generation(self):
        self.assertTrue(len(self.mod.resolve_token("", True)) >= 24)
        self.assertEqual(self.mod.resolve_token("fixed", True), "fixed")
        self.assertEqual(self.mod.resolve_token("", False), "")
        self.assertEqual(self.mod.resolve_token("fixed", False), "fixed")

    def test_version_info_without_abaqus(self):
        info = self.mod._abaqus_version_info()
        self.assertIsInstance(info, dict)   # no Abaqus here: simply empty

    def test_version_info_2027_shape(self):
        """The 2027 kernel exposes abaqus.version + major/minor/update, not session.version."""
        import types
        fake = types.SimpleNamespace(version="2027", majorVersion=6, minorVersion=27,
                                     updateVersion=1, mdbVersion=2716, odbVersion=2716)
        saved_abq = sys.modules.get("abaqus")
        saved_mdb = sys.modules.get("abaqus.mdb")
        try:
            abq_mod = types.ModuleType("abaqus")
            abq_mod.__dict__.update(vars(fake))
            abq_mod.mdb = None
            sys.modules["abaqus"] = abq_mod
            info = self.mod._abaqus_version_info()
            self.assertEqual(info["abaqus_version"], "2027")
            self.assertEqual(info["abaqus_major_version"], 6)
            self.assertEqual(info["abaqus_minor_version"], 27)
            self.assertEqual(info["abaqus_update_version"], 1)
            self.assertEqual(info["mdb_version"], 2716)
            self.assertEqual(info["odb_version"], 2716)
        finally:
            if saved_abq is None:
                sys.modules.pop("abaqus", None)
            else:
                sys.modules["abaqus"] = saved_abq
            if saved_mdb is not None:
                sys.modules["abaqus.mdb"] = saved_mdb

    def test_guard_off_restores_old_behaviour(self):
        mod = load_module(tempfile.mkdtemp(prefix="abqbridge_noguard_"))
        mod.CONFIGURED_TOKEN = "tok"
        mod.TOKEN = "tok"
        mod.GUARD = False
        server = start_server(mod)
        c = Client(server.server_address[1])
        try:
            status, body = c.call("POST", "/execute", raw_body=b'{"code": "result=1"}',
                                  headers={"X-Bridge-Token": "tok",
                                           "Host": "evil.example:49321",
                                           "Origin": "http://evil.example",
                                           "Content-Type": "text/plain"})
            # guard off: Host/Origin are not checked; Content-Type is still
            # required for a JSON body (400), never 403.
            self.assertNotEqual(status, 403)
        finally:
            server._test_stop.set()
            server.server_close()

    def test_auto_token_state_file(self):
        """start_bridge() with no configured token generates one and publishes it."""
        mod = load_module(tempfile.mkdtemp(prefix="abqbridge_auto_"))
        mod.CONFIGURED_TOKEN = ""
        mod.AUTO_TOKEN = True
        # port 0 is not reachable via start_bridge; bind a free port explicitly
        s = socket.socket(); s.bind(("127.0.0.1", 0)); free = s.getsockname()[1]; s.close()
        msg = mod.start_bridge(port=free, block=False)
        stop = attach_pump(mod)
        try:
            self.assertIn("listening", msg)
            self.assertTrue(len(mod.TOKEN) >= 24, "auto token must be generated")
            state = json.load(open(mod.STATE_FILE, encoding="utf-8"))
            self.assertEqual(state["token"], mod.TOKEN)
            self.assertTrue(state["requires_token"])
            c = Client(free)
            self.assertEqual(c.call("GET", "/status")[0], 401)
            self.assertEqual(c.call("GET", "/status", headers={"X-Bridge-Token": mod.TOKEN})[0], 200)
        finally:
            stop.set()
            mod.stop_bridge()

    def test_auto_token_disabled_by_env_or_config(self):
        mod = load_module(tempfile.mkdtemp(prefix="abqbridge_notoken_"))
        mod.CONFIGURED_TOKEN = ""
        mod.AUTO_TOKEN = False
        s = socket.socket(); s.bind(("127.0.0.1", 0)); free = s.getsockname()[1]; s.close()
        mod.start_bridge(port=free, block=False)
        stop = attach_pump(mod)
        try:
            self.assertEqual(mod.TOKEN, "")
            state = json.load(open(mod.STATE_FILE, encoding="utf-8"))
            self.assertEqual(state["token"], "")
            self.assertFalse(state["requires_token"])
            c = Client(free)
            self.assertEqual(c.call("GET", "/status")[0], 200)
        finally:
            stop.set()
            mod.stop_bridge()


if __name__ == "__main__":
    unittest.main(verbosity=2)
