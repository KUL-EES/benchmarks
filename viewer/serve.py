#!/usr/bin/env python3
"""Live viewer for the JUBE runs in runs/: serves a web page on the login node.

    module load JUBE/2.7.1-GCCcore-14.2.0
    python3 viewer/serve.py [--port 8050] [--runs runs]

Then follow the printed instructions: an ssh tunnel from your laptop, and a URL
with an access token. The server only listens on localhost of the login node,
and refuses requests without the token (login nodes are shared with other users).

Requests:
  /               the page (index.html, app.js)
  /api/runs       all runs: id, tags, dates, workpackages done/error/total
  /api/run?id=N   one run's result table, from `jube result -a --style csv`
                  (re-analysed on every request, so it is always up to date; like a
                  manual `jube result -a`, this updates the analysis files in the run)
"""

import argparse
import csv
import getpass
import http.cookies
import http.server
import io
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import urllib.parse
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript")}
COOKIE = "jube_viewer_token"


def run_dirs(runs):
    return sorted(d for d in os.listdir(runs) if re.fullmatch(r"\d{6}", d))


def run_info(runs, d):
    """Summary of one run directory, without calling JUBE."""
    path = os.path.join(runs, d)
    info = {"id": int(d), "tags": [], "start": "", "change": "", "comment": "",
            "wps": 0, "done": 0, "error": 0}
    try:
        root = ET.parse(os.path.join(path, "configuration.xml")).getroot()
        info["tags"] = [t.text for t in root.iter("tag") if t.text]
        comment = root.find("benchmark/comment")
        info["comment"] = (comment.text or "").strip() if comment is not None else ""
    except (OSError, ET.ParseError):
        pass
    try:
        with open(os.path.join(path, "timestamps")) as f:
            for line in f:
                key, _, value = line.partition(":")
                if key.strip() in ("start", "change"):
                    info[key.strip()] = value.strip()
    except OSError:
        pass
    for wp in os.listdir(path):
        wp_path = os.path.join(path, wp)
        if re.fullmatch(r"\d{6}_.*", wp) and os.path.isdir(wp_path):
            info["wps"] += 1
            info["done"] += os.path.exists(os.path.join(wp_path, "done"))
            info["error"] += os.path.exists(os.path.join(wp_path, "error"))
    return info


def run_result(runs, run_id, lock):
    """Result table of one run: {"columns": [...], "rows": [[...], ...]}."""
    cmd = ["jube", "result", runs, "--id", str(run_id), "-a", "--style", "csv"]
    with lock:  # one JUBE analysis at a time: they write into the run directories
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=300)
    rows = [r for r in csv.reader(io.StringIO(p.stdout)) if r]
    # header row: the first row with a jube_wp_id column (not always the first column)
    start = next((i for i, r in enumerate(rows) if "jube_wp_id" in r), None)
    if p.returncode != 0 or start is None:
        msg = (p.stderr or p.stdout).strip().splitlines()
        return {"error": "jube result failed: " + (msg[-1] if msg else "no output")}
    table = []
    for r in rows[start + 1:]:
        if "jube_wp_id" in r:  # a second result table: not used
            break
        table.append(r)
    return {"columns": rows[start], "rows": table}


def make_handler(runs, token, lock):
    class Handler(http.server.BaseHTTPRequestHandler):
        def send(self, code, body, ctype="application/json", headers=()):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            for k, v in headers:
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            query = urllib.parse.parse_qs(url.query)
            # Access: the token from the printed URL is stored in a cookie on the
            # first visit; after that, every request must carry that cookie.
            # Cookies are shared by all ports of localhost: one cookie name per port, so
            # viewers on different ports don't overwrite each other's token.
            name = f"{COOKIE}_{self.server.server_address[1]}"
            if secrets.compare_digest(query.get("token", [""])[0], token):
                return self.send(303, "", "text/plain", [
                    ("Set-Cookie", f"{name}={token}; HttpOnly; SameSite=Strict; Path=/"),
                    ("Location", "/")])
            cookie = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
            if name not in cookie or not secrets.compare_digest(cookie[name].value, token):
                return self.send(403, "Forbidden: open the URL with the token that serve.py printed.\n",
                                 "text/plain")
            try:
                if url.path in STATIC:
                    name, ctype = STATIC[url.path]
                    with open(os.path.join(HERE, name), "rb") as f:
                        return self.send(200, f.read(), ctype)
                if url.path == "/api/runs":
                    return self.send(200, json.dumps([run_info(runs, d) for d in run_dirs(runs)]))
                if url.path == "/api/run":
                    run_id = query.get("id", [""])[0]
                    if not run_id.isdigit() or f"{int(run_id):06d}" not in run_dirs(runs):
                        return self.send(404, json.dumps({"error": f"no run {run_id}"}))
                    return self.send(200, json.dumps(run_result(runs, int(run_id), lock)))
                return self.send(404, json.dumps({"error": "not found"}))
            except Exception as e:  # report to the page instead of dropping the connection
                return self.send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}))

        def log_message(self, fmt, *args):  # keep the terminal quiet, except for errors
            if len(args) > 1 and str(args[1])[:1] in "45":
                sys.stderr.write("%s\n" % (fmt % args))

    return Handler


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8050, help="port on the login node (default 8050)")
    ap.add_argument("--runs", default=os.path.join(os.path.dirname(HERE), "runs"),
                    help="JUBE output directory (default: runs/ next to viewer/)")
    a = ap.parse_args()

    if not shutil.which("jube"):
        sys.exit("serve.py: 'jube' not found; load it first, e.g. module load JUBE/2.7.1-GCCcore-14.2.0")
    runs = os.path.abspath(a.runs)
    if not os.path.isdir(runs):
        sys.exit(f"serve.py: no runs directory {runs}")

    token = secrets.token_urlsafe(24)
    handler = make_handler(runs, token, threading.Lock())
    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", a.port), handler)
    except OSError:  # port in use: let the system pick a free one
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    host = socket.gethostname()
    print(f"""JUBE viewer for {runs}
Serving on {host}, port {port} (localhost only). Stop with Ctrl-C.

1. On your laptop, open an ssh tunnel to THIS login node ({host}):
     ssh -N -L {port}:localhost:{port} {getpass.getuser()}@<address of {host}>
   (use the address you normally ssh to, if it always lands on {host})
2. Open in your browser:
     http://localhost:{port}/?token={token}
""", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
