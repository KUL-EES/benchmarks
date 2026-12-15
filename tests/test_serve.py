"""Tests for viewer/serve.py: access token, run list and run results, with a fake
runs directory and a fake `jube` command (no JUBE needed).

    python3 tests/test_serve.py
"""

import http.client
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "viewer"))
import serve  # noqa: E402

FAKE_JUBE = """#!/bin/sh
# prints a result table like `jube result --style csv` (older column order: wp id second)
echo "benchmark,jube_wp_id,Cores,Walltime (s)"
echo "cclm,0,16,100.00"
echo "cclm,1,32,55.00"
"""


class Serve(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        runs = os.path.join(cls.tmp, "runs")
        run = os.path.join(runs, "000007")
        for wp, flag in (("000000_submit_job", "done"), ("000001_submit_job", "error")):
            os.makedirs(os.path.join(run, wp))
            open(os.path.join(run, wp, flag), "w").close()
        with open(os.path.join(run, "configuration.xml"), "w") as f:
            f.write('<jube><selection><tag>cclm</tag><tag>strong</tag></selection>'
                    '<benchmark><comment>Run benchmark</comment></benchmark></jube>')
        with open(os.path.join(run, "timestamps"), "w") as f:
            f.write("start: 2026-12-02 10:00:00\nchange: 2026-12-02 11:00:00\n")
        bindir = os.path.join(cls.tmp, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "jube"), "w") as f:
            f.write(FAKE_JUBE)
        os.chmod(os.path.join(bindir, "jube"), 0o755)
        cls.old_path = os.environ["PATH"]
        os.environ["PATH"] = bindir + os.pathsep + cls.old_path

        cls.token = "secret-token"
        handler = serve.make_handler(runs, cls.token, threading.Lock())
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.cookie = f"{serve.COOKIE}_{cls.port}={cls.token}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        os.environ["PATH"] = cls.old_path
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def get(self, path, cookie=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers={"Cookie": cookie} if cookie else {})
        r = c.getresponse()
        body = r.read().decode()
        c.close()
        return r.status, dict(r.getheaders()), body

    def test_listens_on_localhost_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_refused_without_or_with_wrong_token(self):
        self.assertEqual(self.get("/api/runs")[0], 403)
        self.assertEqual(self.get("/?token=wrong")[0], 403)
        self.assertEqual(self.get("/api/runs", f"{serve.COOKIE}_{self.port}=wrong")[0], 403)
        self.assertEqual(self.get("/api/runs", f"{serve.COOKIE}_1={self.token}")[0], 403)  # other port's cookie
        self.assertEqual(self.get("/api/runs", 'garbage="unterminated; x')[0], 403)

    def test_token_sets_cookie_for_this_port(self):
        status, headers, _ = self.get(f"/?token={self.token}")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/")
        cookie = headers["Set-Cookie"]
        self.assertTrue(cookie.startswith(f"{serve.COOKIE}_{self.port}={self.token};"))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)

    def test_page_and_run_list(self):
        self.assertEqual(self.get("/", self.cookie)[0], 200)
        self.assertEqual(self.get("/app.js", self.cookie)[0], 200)
        status, _, body = self.get("/api/runs", self.cookie)
        self.assertEqual(status, 200)
        runs = json.loads(body)
        self.assertEqual(len(runs), 1)
        r = runs[0]
        self.assertEqual((r["id"], r["tags"], r["start"]), (7, ["cclm", "strong"], "2026-12-02 10:00:00"))
        self.assertEqual((r["wps"], r["done"], r["error"]), (2, 1, 1))

    def test_run_result(self):
        status, _, body = self.get("/api/run?id=7", self.cookie)
        self.assertEqual(status, 200)
        d = json.loads(body)
        self.assertEqual(d["columns"], ["benchmark", "jube_wp_id", "Cores", "Walltime (s)"])
        self.assertEqual(d["rows"], [["cclm", "0", "16", "100.00"], ["cclm", "1", "32", "55.00"]])

    def test_unknown_or_malformed_run_id(self):
        for q in ("99", "../x", "", "7;ls"):
            self.assertEqual(self.get(f"/api/run?id={q}", self.cookie)[0], 404, q)
        self.assertEqual(self.get("/etc/passwd", self.cookie)[0], 404)


if __name__ == "__main__":
    unittest.main()
