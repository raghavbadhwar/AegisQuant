import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from providers import ProviderError, WaitingForWorker, get_response


def options(phase="build"):
    return {
        "provider": "exchange",
        "task": {"id": "write-1", "role": phase},
        "attempt": 1,
        "prior_error": "",
        "context": {"data": "approved"},
        "exchange": None,
        "model": None,
        "endpoint": "http://127.0.0.1:11434",
        "timeout": 2,
    }


class Tests(unittest.TestCase):
    def test_exchange_safe(self):
        with tempfile.TemporaryDirectory() as td:
            kw = options()
            kw["exchange"] = Path(td)
            with self.assertRaises(WaitingForWorker):
                get_response(**kw)
            req = Path(td) / "write-1" / "1.request.json"
            h = json.loads(req.read_bytes())["request_id"]
            with self.assertRaises(WaitingForWorker):
                get_response(**kw)
            self.assertEqual(h, json.loads(req.read_bytes())["request_id"])
            path = req.with_name("1.json")
            path.write_text(
                json.dumps(
                    {
                        "request_id": h,
                        "response": {"files": {"app.py": "print(1)"}, "summary": "ok"},
                    }
                )
            )
            self.assertEqual(get_response(**kw)["files"], {"app.py": "print(1)"})
            kw["context"] = {"changed": "now"}
            with self.assertRaises(ProviderError):
                get_response(**kw)
            path.unlink()
            path.symlink_to("/dev/null")
            with self.assertRaises(OSError):
                get_response(**kw)

    def test_schema(self):
        with tempfile.TemporaryDirectory() as td:
            for role, good, bad in [
                (
                    "test",
                    {
                        "files": {"tests/t.py": "def test_a(): assert True"},
                        "summary": "test",
                    },
                    {"files": {"../outside": "bad"}, "summary": "bad"},
                ),
                (
                    "review",
                    {"decision": "approve", "reasons": ["a"], "summary": "ok"},
                    {"decision": "approve", "reasons": [], "summary": "ok"},
                ),
                (
                    "research",
                    {
                        "findings": [
                            {"claim": "one", "source_id": "s", "excerpt": "one"}
                        ],
                        "summary": "ok",
                    },
                    {"findings": [{"claim": "one", "excerpt": "one"}], "summary": "ok"},
                ),
            ]:
                kw = options(role)
                kw["exchange"] = Path(td)
                req = Path(td) / "write-1" / "1.request.json"
                resp = req.with_name("1.json")
                resp.unlink(missing_ok=True)
                with self.assertRaises(WaitingForWorker):
                    get_response(**kw)
                h = json.loads(req.read_bytes())["request_id"]
                resp.write_text(json.dumps({"response": good, "request_id": h}))
                self.assertEqual(get_response(**kw), good)
                resp.write_text(json.dumps({"response": bad, "request_id": h}))
                with self.assertRaises(ProviderError):
                    get_response(**kw)

    def test_loopback(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, q))
                if self.path == "/api/show":
                    if q["model"] == "proxy":
                        self.send_response(307)
                        self.send_header("Location", "http://example.invalid/")
                        self.end_headers()
                        return
                    if q["model"] == "slow":
                        time.sleep(0.5)
                        return
                    body = {
                        "model_info": {
                            "general.architecture": "toy",
                            "toy.context_length": 8192,
                        }
                    }
                    if q["model"] == "remote":
                        body["remote_host"] = "example.invalid"
                elif self.path == "/api/chat":
                    body = {
                        "done": True,
                        "message": {
                            "role": "assistant",
                            "content": '{"summary":"done","files":{"a.py":"x=1"}}',
                        },
                    }
                else:
                    raise AssertionError(self.path)
                raw = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            kw = options()
            kw.update(
                provider="ollama",
                model="fake",
                endpoint=f"http://localhost:{srv.server_port}/api/chat",
            )
            with patch.dict(os.environ, {"HTTP_PROXY": "http://192.0.2.2:9"}):
                self.assertEqual(get_response(**kw)["files"], {"a.py": "x=1"})
            self.assertEqual([x[0] for x in requests], ["/api/show", "/api/chat"])
            self.assertNotIn("tools", requests[1][1])
            self.assertFalse(requests[1][1]["stream"])
            for name in ("remote", "proxy", "thing:cloud"):
                kw["model"] = name
                with self.assertRaises(ProviderError):
                    get_response(**kw)
            self.assertEqual(len([z for z in requests if z[0] == "/api/chat"]), 1)
            kw["model"] = "slow"
            kw["timeout"] = 0.09
            start = time.monotonic()
            with self.assertRaises(ProviderError):
                get_response(**kw)
            self.assertLess(time.monotonic() - start, 0.35)
            kw["model"] = "fake"
            kw["timeout"] = 2
            kw["context"] = {"long": "a" * 8500}
            with self.assertRaisesRegex(ProviderError, "context budget"):
                get_response(**kw)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(1)

    def test_invalid_endpoint(self):
        for endpoint in [
            "https://127.0.0.1",
            "http://192.0.2.1",
            "http://name.invalid",
            "http://127.0.0.1:0",
            "http://127.0.0.1/a",
            "http://name:token@localhost:1443",
            "http://[::1]/api/chat?q=hi",
        ]:
            kw = options()
            kw.update(provider="ollama", model="test", endpoint=endpoint)
            with self.assertRaises(ProviderError):
                get_response(**kw)


if __name__ == "__main__":
    unittest.main(verbosity=2)
