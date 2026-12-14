#!/usr/bin/env python3
"""Zentrale-Sync – verschlüsselter Briefkasten für die Shop-Zentrale (Buddy's Hockey).

Der Server speichert nur verschlüsselte Daten (AES-GCM, verschlüsselt auf dem Gerät).
Er kann nichts lesen und kennt keinen Schlüssel. Jedes Postfach wird über ein
Zugangs-Kürzel (X-Box, 64 Hex-Zeichen, aus dem Kopplungscode abgeleitet) angesprochen.

Endpunkte (beliebiges Präfix davor erlaubt, z. B. /zentrale-sync/v1/state):
  HEAD/GET  /v1/<doc>   -> Inhalt + Kopfzeile X-Ver (0 = noch leer)
  PUT       /v1/<doc>   -> nur wenn X-If-Ver == aktuelle Version, sonst 409
  doc = state | art

Nur Python-Standardbibliothek. Läuft hinter nginx/Apache (HTTPS) auf 127.0.0.1.
"""
import os, re, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

DATA = os.environ.get("ZS_DATA", "/var/lib/zentrale-sync")
HOST = os.environ.get("ZS_HOST", "127.0.0.1")
PORT = int(os.environ.get("ZS_PORT", "8787"))
MAX_BYTES = int(os.environ.get("ZS_MAX_BYTES", str(40 * 1024 * 1024)))   # 40 MB je Dokument
MAX_BOXES = int(os.environ.get("ZS_MAX_BOXES", "20"))                    # Schutz gegen Zumüllen
DOCS = {"state", "art"}
PATH_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*v1/(state|art)/?$")
BOX_RE = re.compile(r"^[0-9a-f]{64}$")
LOCK = threading.Lock()


def box_dir(box):
    return os.path.join(DATA, box)


def read_ver(box, doc):
    try:
        with open(os.path.join(box_dir(box), doc + ".ver")) as f:
            return int(f.read().strip() or 0)
    except FileNotFoundError:
        return 0


class Handler(BaseHTTPRequestHandler):
    server_version = "zentrale-sync/1"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # nur Fehler ins Journal
        pass

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, PUT, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "X-Box, X-If-Ver, Content-Type")
        self.send_header("Access-Control-Expose-Headers", "X-Ver")
        self.send_header("Access-Control-Max-Age", "86400")
        self.send_header("Cache-Control", "no-store")

    def reply(self, code, body=b"", ver=None, ctype="application/octet-stream"):
        self.send_response(code)
        self.cors()
        if ver is not None:
            self.send_header("X-Ver", str(ver))
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def target(self):
        m = PATH_RE.match(self.path.split("?")[0])
        box = (self.headers.get("X-Box") or "").strip().lower()
        if not m or not BOX_RE.match(box):
            return None, None
        return box, m.group(1)

    def do_OPTIONS(self):
        self.reply(204)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self.path.split("?")[0].rstrip("/").endswith("/ping") or self.path in ("/ping", "/"):
            return self.reply(200, b"zentrale-sync ok", ctype="text/plain")
        box, doc = self.target()
        if not box:
            return self.reply(400, b"bad request", ctype="text/plain")
        with LOCK:
            ver = read_ver(box, doc)
            if ver == 0:
                return self.reply(200, b"", ver=0)
            try:
                with open(os.path.join(box_dir(box), doc + ".bin"), "rb") as f:
                    body = f.read()
            except FileNotFoundError:
                return self.reply(200, b"", ver=0)
        self.reply(200, body, ver=ver)

    def do_PUT(self):
        box, doc = self.target()
        if not box:
            return self.reply(400, b"bad request", ctype="text/plain")
        try:
            n = int(self.headers.get("Content-Length") or "-1")
            want = int(self.headers.get("X-If-Ver") or "-1")
        except ValueError:
            return self.reply(400, b"bad request", ctype="text/plain")
        if n < 1 or n > MAX_BYTES:
            return self.reply(413, b"too large", ctype="text/plain")
        body = self.rfile.read(n)
        if len(body) != n:
            return self.reply(400, b"short body", ctype="text/plain")
        with LOCK:
            d = box_dir(box)
            if not os.path.isdir(d):
                existing = [x for x in os.listdir(DATA) if BOX_RE.match(x)]
                if len(existing) >= MAX_BOXES:
                    return self.reply(507, b"too many boxes", ctype="text/plain")
                os.makedirs(d, mode=0o700)
            cur = read_ver(box, doc)
            if want != cur:
                return self.reply(409, b"version conflict", ver=cur, ctype="text/plain")
            tmp = os.path.join(d, doc + ".bin.tmp")
            with open(tmp, "wb") as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, os.path.join(d, doc + ".bin"))
            new = cur + 1
            with open(os.path.join(d, doc + ".ver.tmp"), "w") as f:
                f.write(str(new))
            os.replace(os.path.join(d, doc + ".ver.tmp"), os.path.join(d, doc + ".ver"))
        self.reply(200, b"", ver=new)


def main():
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print(f"zentrale-sync läuft auf {HOST}:{PORT}, Daten in {DATA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
