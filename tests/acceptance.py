"""Exercise the shipped binary through its public CLI and wire protocols.

No Docker installation, CI credentials or non-loopback network access needed.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BIN = Path(os.environ.get("CROWDCI_BIN", ".build/crowdci")).resolve()
ROOT = Path(__file__).resolve().parents[1]


def wait_until(predicate, seconds=15):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if predicate():
            return
        time.sleep(0.08)
    raise AssertionError("timed out waiting for service state")


@contextlib.contextmanager
def serve(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(2)


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, value=None):
        data = b"" if value is None else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


class Docker(JsonHandler):
    def do_GET(self):
        path = self.path.removeprefix("/v1.47")
        self.server.calls.append(("GET", path))
        if path == "/info":
            self.reply(200, dict(ID="engine-one", OSType="linux", Architecture="aarch64",
                                 NCPU=4, MemTotal=4 * 1024**3, Runtimes={"runc": {}}, **self.server.limits))
        elif path.startswith("/images/"):
            self.reply(200, {"Os": "linux", "Architecture": "arm64"})
        elif path.startswith("/containers/") and "-runner/" in path:
            name = path.split("/")[2].removesuffix("-runner")
            labels = {"io.crowdci.managed": "true", "io.crowdci.lease": name}
            if self.server.foreign:
                labels["io.crowdci.lease"] = "belongs-to-someone-else"
            self.reply(200, {"Id": "a" * 64, "Config": {"Labels": labels},
                             "State": {"Running": False, "ExitCode": 0}})
        else:
            self.reply(404)

    def do_DELETE(self):
        self.server.calls.append(("DELETE", self.path))
        self.reply(204)


class Controller(JsonHandler):
    def do_POST(self):
        if self.headers.get("Authorization") != "Bearer " + self.server.token:
            self.reply(401)
            return
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, data))
        if self.path == "/v1/check":
            self.reply(200, [{"label": "lab-arm64", "fit": self.server.fit}])
        elif self.path == "/v1/complete":
            self.reply(self.server.ack)
        elif self.path == "/v1/poll":
            self.reply(200, {"action": "wait"})
        else:
            self.reply(404)

    def do_GET(self):
        self.server.checks.append(self.path)
        self.reply(204 if self.headers.get("Authorization") == "Bearer " + self.server.token else 401)


class Acceptance(unittest.TestCase):
    def setUp(self):
        # Unix socket paths are short on Darwin and Linux.
        self.tmp = tempfile.TemporaryDirectory(prefix="ci-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "agent"
        self.state.mkdir(mode=0o700)
        self.socket = self.root / "daemon.sock"
        self.key = self.root / "worker.token"
        self.cmd("keygen", self.key)
        self.token = self.key.read_text().strip()
        self.assertEqual(len(self.token), 64)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        self.config = json.loads((ROOT / "examples/agent.json").read_text())
        self.config["config"].update(state=str(self.state), token_file=str(self.key), poll_seconds=1)
        self.config["config"]["executor"]["config"]["socket"] = str(self.socket)
        self.config_file = self.root / "input.json"
        self.write()

    def write(self):
        self.config_file.write_text(json.dumps(self.config))

    def cmd(self, *args, ok=True, stdin=""):
        result = subprocess.run([BIN, *args], timeout=20, capture_output=True, text=True, input=stdin)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        if hasattr(self, "token"):
            self.assertNotIn(self.token, result.stdout + result.stderr)
        return result

    @contextlib.contextmanager
    def agent(self, expect_exit=True):
        proc = subprocess.Popen([BIN, "run", self.config_file], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            yield proc
        finally:
            proc.terminate()
            try:
                out, err = proc.communicate(timeout=6)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            self.assertNotIn(self.token, out + err)
            if expect_exit:
                self.assertEqual(proc.returncode, 0, err)

    @contextlib.contextmanager
    def services(self):
        with serve(socketserver.UnixStreamServer(str(self.socket), Docker)) as engine, \
                serve(ThreadingHTTPServer(("127.0.0.1", 0), Controller)) as control:
            engine.calls = []
            engine.foreign = False
            engine.limits = dict(CpuCfsPeriod=True, CpuCfsQuota=True, MemoryLimit=True,
                                 SwapLimit=True, PidsLimit=True)
            control.calls = []
            control.checks = []
            control.ack = 204
            control.fit = "compatible"
            control.token = self.token
            self.config["config"]["controller"] = f"http://127.0.0.1:{control.server_port}"
            self.write()
            yield engine, control

    def test_init_creates_private_usable_files_and_never_rotates_a_key(self):
        target = self.root / "example"
        self.cmd("init", target, "evil/../path", ok=False)
        self.assertFalse(target.exists())
        self.cmd("init", target, "example/project")
        self.assertEqual(target.stat().st_mode & 0o777, 0o700)
        key = (target / "agent.token").read_bytes()
        self.assertEqual(len(key.strip()), 64)
        self.assertFalse((target / "github.token").exists())
        self.cmd("init", target, "example/other", ok=False)
        self.assertEqual((target / "agent.token").read_bytes(), key)
        for file in ("controller.json", "agent.json"):
            self.cmd("check", target / file)
            self.assertEqual((target / file).stat().st_mode & 0o777, 0o600)
            self.assertNotIn(key.strip(), (target / file).read_bytes())
        cfg = json.loads((target / "controller.json").read_text())["config"]
        self.assertFalse(cfg["behind_proxy"])
        self.assertEqual(cfg["repositories"], ["example/project"])
        self.assertEqual(cfg["pools"][0]["mode"], "plain")
        self.cmd("run", target / "controller.json", ok=False)

    def test_join_only_writes_after_authentication_and_does_not_take_work(self):
        target = self.root / "new-device"
        with self.services() as (engine, control):
            origin = self.config["config"]["controller"]
            for key in ("", "word", " " + self.token, self.token * 2, self.token + "\n\n", "a" * 8192):
                self.cmd("join", target, origin, stdin=key, ok=False)
            for args in [("--socket",), ("--socket", "relative"), ("--socket", str(target / "agent.token")),
                         ("--builder", "--builder"), ("--dedicated-native", "--builder"), ("--unknown",)]:
                self.cmd("join", target, origin, *args, stdin=self.token, ok=False)
            self.assertFalse(target.exists())
            self.assertFalse(control.checks)
            self.cmd("join", target, origin, stdin=secrets.token_hex(32), ok=False)
            self.assertFalse(target.exists())
            self.cmd("join", target, origin, "--socket", self.socket, stdin=self.token + "\n")
            self.assertEqual(control.checks, ["/v1/check", "/v1/check"])
            self.assertFalse(engine.calls or control.calls)
            self.assertEqual({p.name for p in target.iterdir()}, {"agent.token", "agent.json", "agent-state"})
            self.assertEqual((target / "agent.token").read_text().strip(), self.token)
            self.assertEqual((target / "agent.token").stat().st_mode & 0o777, 0o600)
            self.assertEqual((target / "agent-state").stat().st_mode & 0o777, 0o700)
            self.assertEqual(target.stat().st_mode & 0o777, 0o700)
            config = target / "agent.json"
            self.assertNotIn(self.token, config.read_text())
            settings = json.loads(config.read_text())["config"]
            self.assertIsNone(settings["executor"]["config"].get("builder"))
            self.assertEqual(settings["input_idle_seconds"], 300 if sys.platform == "darwin" else 0)
            self.cmd("join", target, origin, "--builder", stdin=self.token, ok=False)
            self.cmd("pause", config)
            self.assertEqual(json.loads(self.cmd("doctor", config).stdout)["offer"]["availability"], "paused")
            builder = self.root / "builder"
            self.cmd("join", builder, origin, "--builder", "--socket", self.socket, stdin=self.token + "\r\n")
            config = builder / "agent.json"
            self.cmd("check", config)
            limits = json.loads(config.read_text())["config"]["executor"]["config"]["builder"]
            self.assertEqual(limits, {"memory_mb": 2048, "cpu_millis": 1500})
            self.assertFalse(any(path == "/v1/poll" for path, _ in control.calls))

    def test_cannot_offer_a_daemon_that_cannot_enforce_limits(self):
        with self.services() as (engine, control):
            for limit in list(engine.limits):
                engine.limits[limit] = False
                self.cmd("doctor", self.config_file, ok=False)
                del engine.limits[limit]
                self.cmd("doctor", self.config_file, ok=False)
                engine.limits[limit] = True
            self.assertFalse(control.calls)
            self.assertTrue(all(path == "/info" for _, path in engine.calls))

    def test_examples_are_real_configurations(self):
        for example in (ROOT / "examples").glob("*.json"):
            self.cmd("check", example)
        self.assertIn("CrowdCI", self.cmd("--help").stdout)
        self.assertIn("crowdci", self.cmd("--version").stdout)
        self.cmd("unknown", self.config_file, ok=False)
        self.cmd("run", self.config_file, "ignored", ok=False)
        hw = json.loads(self.cmd("hardware", self.root).stdout)
        self.assertGreater(hw["memory_mb"], 0)
        self.assertGreater(hw["logical_cpus"], 0)
        self.assertGreater(hw["disk_total_mb"], 0)
        self.assertLessEqual(hw["available_mb"], hw["memory_mb"])
        self.assertLessEqual(hw["disk_free_mb"], hw["disk_total_mb"])
        if sys.platform == "linux":
            self.assertEqual(hw["graphics"]["metal"], 0)

    def test_bad_config_and_secrets_fail_before_network(self):
        self.cmd("keygen", self.key, ok=False)
        self.assertEqual(self.key.read_text().strip(), self.token)
        original = self.config_file.read_text()
        for bad in [original + "{}", original.replace("127.0.0.1", "example.org"),
                    original.replace('"role":', '"extra":1,"role":'),
                    original.replace('"role":', '"role":"agent","role":'),
                    original.replace('"role":', '"nested":"' + self.token + '","role":'),
                    original.replace(str(self.key), str(self.state / "status.json")),
                    original.replace(str(self.socket), str(self.key)),
                    original.replace(str(self.socket), str(self.state / "worker.json")),
                    original.replace('"memory_mb": 2048', '"memory_mb": 0')]:
            self.config_file.write_text(bad)
            self.cmd("check", self.config_file, ok=False)
        self.write()
        self.key.chmod(0o644)
        self.cmd("run", self.config_file, ok=False)
        self.key.chmod(0o600)
        other = self.root / "other"
        self.key.rename(other)
        self.key.symlink_to(other)
        self.cmd("run", self.config_file, ok=False)

    def test_inventory_pause_lock_and_drain(self):
        with self.services() as (engine, control):
            control.fit = "platform_mismatch"
            self.cmd("doctor", self.config_file, ok=False)
            control.fit = "compatible"
            response = json.loads(self.cmd("doctor", self.config_file).stdout)
            self.assertEqual(response["pools"][0]["fit"], "compatible")
            info = response["offer"]
            control.calls.clear()
            self.assertEqual(info["engine"]["platform"], "linux/arm64")
            self.assertEqual(info["capacity"]["memory_mb"], 4096)
            self.cmd("health", self.config_file, ok=False)
            self.cmd("pause", self.config_file)
            with self.agent():
                wait_until(lambda: control.calls)
                self.cmd("health", self.config_file)
                self.assertEqual(control.calls[0][1]["availability"], "paused")
                self.cmd("run", self.config_file, ok=False)
                self.cmd("resume", self.config_file)
                wait_until(lambda: any(d["availability"] != "paused" for _, d in control.calls))
                self.assertTrue(all(method == "GET" for method, _ in engine.calls))
            self.cmd("health", self.config_file, ok=False)
            self.assertEqual(json.loads(self.cmd("status", self.config_file).stdout)["operation"], "stopped")
            for f in self.state.iterdir():
                self.assertNotIn(self.token, f.read_text())

    def recovery(self):
        ticket = {"id": secrets.token_hex(16), "engine": {"id": hashlib.sha256(b"engine-one").hexdigest(), "platform": "linux/arm64"},
                  "pool": {"label": "lab-arm64", "platform": "linux/arm64", "mode": "plain"},
                  "deadline": 1}
        journal = self.state / "worker.json"
        journal.write_text(json.dumps(dict(phase="assigned", ticket=ticket)))
        journal.chmod(0o600)
        return journal, ticket

    def test_partial_cleanup_then_lost_completion(self):
        with self.services() as (engine, control):
            journal, ticket = self.recovery()
            engine.foreign = True
            with self.agent():
                wait_until(lambda: any("-runner/" in path for _, path in engine.calls))
            self.assertFalse(any(method == "DELETE" for method, _ in engine.calls))
            self.assertEqual(control.calls, [])
            self.assertEqual(json.loads(journal.read_text())["phase"], "assigned")
            engine.foreign = False
            control.ack = 503
            with self.agent():
                wait_until(lambda: control.calls)
            self.assertEqual(control.calls[0], ("/v1/complete", {"id": ticket["id"], "engine": ticket["engine"]}))
            self.assertEqual(json.loads(journal.read_text())["phase"], "cleaned")
            control.ack = 204
            with self.agent():
                wait_until(lambda: len(control.calls) >= 3)
            self.assertEqual(control.calls[1], control.calls[0])
            self.assertEqual(control.calls[2][0], "/v1/poll")
            self.assertEqual(json.loads(journal.read_text())["phase"], "idle")
            deletes = [path for method, path in engine.calls if method == "DELETE"]
            self.assertEqual(deletes, ["/v1.47/containers/" + "a" * 64 + "?force=1&v=1"])

    def test_a_switched_engine_never_acknowledges_someone_elses_cleanup(self):
        with self.services() as (engine, control):
            journal, _ = self.recovery()
            journal.write_text(journal.read_text().replace(hashlib.sha256(b"engine-one").hexdigest(), "another-engine"))
            with self.agent():
                wait_until(lambda: engine.calls)
            self.assertEqual(control.calls, [])
            self.assertTrue(all(path == "/info" for _, path in engine.calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
