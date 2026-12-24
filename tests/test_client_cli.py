"""Drive the bundled bridge_client.py CLI against an in-process 1.4.0 bridge."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLIENT = os.path.join(ROOT, "client", "bridge_client.py")
if not os.path.exists(CLIENT):
    CLIENT = os.path.join(ROOT, "repo", "client", "bridge_client.py")
sys.path.insert(0, HERE)
import test_bridge_http as T  # noqa: E402


class ClientCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state_dir = tempfile.mkdtemp(prefix="abqbridge_cli_")
        cls.mod = T.load_module(cls.state_dir)
        cls.mod.CONFIGURED_TOKEN = "cli-token"
        cls.mod.TOKEN = "cli-token"
        cls.mod.GUARD = True
        cls.mod.HOST = "127.0.0.1"
        s = socket.socket(); s.bind(("127.0.0.1", 0)); cls.port = s.getsockname()[1]; s.close()
        cls.mod.start_bridge(port=cls.port, block=False)
        cls.stop = T.attach_pump(cls.mod)

    @classmethod
    def tearDownClass(cls):
        cls.stop.set()
        cls.mod.stop_bridge()

    def run_cli(self, *args, env=None):
        e = dict(os.environ)
        e["ABAQUS_HTTP_STATE_DIR"] = self.state_dir
        e["no_proxy"] = "127.0.0.1,localhost"
        e.pop("ABAQUS_HTTP_TOKEN", None)
        if env:
            e.update(env)
        p = subprocess.run([sys.executable, CLIENT] + list(args), capture_output=True,
                           text=True, env=e, timeout=60)
        return p.returncode, p.stdout, p.stderr

    def test_health_no_token(self):
        rc, out, err = self.run_cli("--port", str(self.port), "health")
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["ok"], True)

    def test_status_with_state_token(self):
        # no --port: state file (ABAQUS_HTTP_STATE_DIR) gives port + token
        rc, out, err = self.run_cli("status")
        self.assertEqual(rc, 0, err + out)
        self.assertIn("endpoint", out)

    def test_status_forbidden_without_token_when_port_given(self):
        rc, out, err = self.run_cli("--port", str(self.port), "status")
        self.assertEqual(rc, 1)
        self.assertIn("token", err.lower())

    def test_exec_then_last_and_result(self):
        rc, out, err = self.run_cli("exec", "result = 21*2")
        self.assertEqual(rc, 0, err + out)
        self.assertEqual(json.loads(out), 42)
        rc, out, err = self.run_cli("last")
        self.assertEqual(rc, 0, err + out)
        entry = json.loads(out)
        self.assertEqual(entry["result"]["return_value"], 42)
        seq = entry["seq"]
        rc, out, err = self.run_cli("result", "--seq", str(seq))
        self.assertEqual(rc, 0, err + out)
        self.assertEqual(json.loads(out)["result"]["return_value"], 42)

    def test_proxy_env_is_ignored_for_loopback(self):
        env = {"http_proxy": "http://127.0.0.1:1", "https_proxy": "http://127.0.0.1:1",
               "HTTP_PROXY": "http://127.0.0.1:1", "HTTPS_PROXY": "http://127.0.0.1:1",
               "no_proxy": "", "NO_PROXY": ""}
        rc, out, err = self.run_cli("--port", str(self.port), "--token", "cli-token", "status", env=env)
        self.assertEqual(rc, 0, err + out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
