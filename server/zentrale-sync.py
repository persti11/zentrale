#!/usr/bin/env python3
"""Zentrale-Sync – verschlüsselter Briefkasten für die Shop-Zentrale (Buddy's Hockey).

Der Server speichert nur verschlüsselte Daten (AES-GCM, verschlüsselt auf dem Gerät).
Er kann nichts lesen und kennt keinen Schlüssel. Jedes Postfach wird über ein
Zugangs-Kürzel (X-Box, 64 Hex-Zeichen, aus dem Kopplungscode abgeleitet) angesprochen.

Endpunkte (beliebiges Präfix davor erlaubt, z. B. /zentrale-sync/v1/state):
  HEAD/GET  /v1/<doc>   -> Inhalt + Kopfzeile X-Ver (0 = noch leer)
  PUT       /v1/<doc>   -> nur wenn X-If-Ver == aktuelle Version, sonst 409
  doc = state | art
  GET       /v1/snaps          -> Liste der Sicherungen (JSON)
  GET       /v1/snap/<kennung> -> eine Sicherung (verschlüsselt wie der Stand)

  GET/PUT/DELETE /v1/ph/<kennung> -> ein Foto zu einer Reklamation (verschlüsselt)

Fotos werden nach ZS_PH_DAYS Tagen (Standard 180) automatisch entfernt.

Sicherungen: nach jeder Änderung des Stands wird eine Kopie für die laufende Stunde
abgelegt. Aufgehoben werden die Stunden-Stände der letzten 24 Stunden und je Tag der
letzte Stand der vergangenen 14 Tage. Auch die Sicherungen sind nur Datensalat.

Nur Python-Standardbibliothek. Läuft hinter nginx/Apache (HTTPS) auf 127.0.0.1.
"""
import calendar, json, os, re, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

DATA = os.environ.get("ZS_DATA", "/var/lib/zentrale-sync")
HOST = os.environ.get("ZS_HOST", "127.0.0.1")
PORT = int(os.environ.get("ZS_PORT", "8787"))
MAX_BYTES = int(os.environ.get("ZS_MAX_BYTES", str(40 * 1024 * 1024)))   # 40 MB je Dokument
MAX_BOXES = int(os.environ.get("ZS_MAX_BOXES", "20"))                    # Schutz gegen Zumüllen
DOCS = {"state", "art"}
PATH_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*v1/(state|art)/?$")
BOX_RE = re.compile(r"^[0-9a-f]{64}$")
SNAP_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*v1/snap/(\d{4}-\d{2}-\d{2}_\d{2})/?$")
SNAPS_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*v1/snaps/?$")
SNAP_FILE = re.compile(r"^state-(\d{4}-\d{2}-\d{2}_\d{2})\.bin$")
PH_RE = re.compile(r"^/(?:[A-Za-z0-9._-]+/)*v1/ph/([a-z0-9]{8,40})/?$")
PH_MAX_BYTES = int(os.environ.get("ZS_PH_MAX_BYTES", str(12 * 1024 * 1024)))   # je Foto
PH_MAX_COUNT = int(os.environ.get("ZS_PH_MAX_COUNT", "4000"))                  # je Postfach
PH_DAYS = int(os.environ.get("ZS_PH_DAYS", "180"))
KEEP_HOURS = int(os.environ.get("ZS_KEEP_HOURS", "24"))
KEEP_DAYS = int(os.environ.get("ZS_KEEP_DAYS", "14"))
LOCK = threading.Lock()


def snap_keep(ids, now):
    """Welche Sicherungen bleiben: alle der letzten KEEP_HOURS Stunden, sonst je Tag die letzte (KEEP_DAYS Tage)."""
    keep, last = set(), {}
    for i in sorted(ids):
        try:
            t = calendar.timegm(time.strptime(i, "%Y-%m-%d_%H"))
        except ValueError:
            continue
        age = now - t
        if age <= KEEP_HOURS * 3600:
            keep.add(i)
        if age <= (KEEP_DAYS + 1) * 86400:
            last[i[:10]] = i
    days = sorted(last)[-(KEEP_DAYS + 1):]
    return keep | {last[d] for d in days}


def snap_write(d, now=None):
    """Aktuellen Stand als Sicherung der laufenden Stunde ablegen (Kennung in UTC; Hardlink, kostet keinen Platz extra)."""
    now = now or time.time()
    sd = os.path.join(d, "snap")
    try:
        os.makedirs(sd, mode=0o700, exist_ok=True)
        dst = os.path.join(sd, "state-" + time.strftime("%Y-%m-%d_%H", time.gmtime(now)) + ".bin")
        tmp = dst + ".tmp"
        if os.path.exists(tmp):
            os.remove(tmp)
        try:
            os.link(os.path.join(d, "state.bin"), tmp)
        except OSError:
            import shutil
            shutil.copyfile(os.path.join(d, "state.bin"), tmp)
        os.replace(tmp, dst)
        ids = [m.group(1) for m in (SNAP_FILE.match(x) for x in os.listdir(sd)) if m]
        keep = snap_keep(ids, now)
        for i in ids:
            if i not in keep:
                os.remove(os.path.join(sd, "state-" + i + ".bin"))
    except OSError as e:  # Sicherung darf den Abgleich nie stören
        print("Sicherung fehlgeschlagen:", e, flush=True)


def box_dir(box):
    return os.path.join(DATA, box)


def read_ver(box, doc):
    try:
        with open(os.path.join(box_dir(box), doc + ".ver")) as f:
            return int(f.read().strip() or 0)
    except FileNotFoundError:
        return 0


class Handler(BaseHTTPRequestHandler):
    server_version = "zentrale-sync/3"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # nur Fehler ins Journal
        pass

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, PUT, DELETE, OPTIONS")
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
            return self.reply(200, b"zentrale-sync ok 3", ctype="text/plain")
        path = self.path.split("?")[0]
        box0 = (self.headers.get("X-Box") or "").strip().lower()
        if BOX_RE.match(box0) and SNAPS_RE.match(path):
            sd = os.path.join(box_dir(box0), "snap")
            out = []
            with LOCK:
                if os.path.isdir(sd):
                    for x in sorted(os.listdir(sd), reverse=True):
                        m = SNAP_FILE.match(x)
                        if m:
                            out.append({"id": m.group(1), "n": os.path.getsize(os.path.join(sd, x))})
            return self.reply(200, json.dumps(out).encode(), ctype="application/json")
        mp = PH_RE.match(path)
        if BOX_RE.match(box0) and mp:
            try:
                with open(os.path.join(box_dir(box0), "ph", mp.group(1) + ".bin"), "rb") as f:
                    return self.reply(200, f.read())
            except FileNotFoundError:
                return self.reply(404, b"not found", ctype="text/plain")
        ms = SNAP_RE.match(path)
        if BOX_RE.match(box0) and ms:
            try:
                with LOCK, open(os.path.join(box_dir(box0), "snap", "state-" + ms.group(1) + ".bin"), "rb") as f:
                    return self.reply(200, f.read())
            except FileNotFoundError:
                return self.reply(404, b"not found", ctype="text/plain")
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

    def do_DELETE(self):
        box0 = (self.headers.get("X-Box") or "").strip().lower()
        mp = PH_RE.match(self.path.split("?")[0])
        if not (BOX_RE.match(box0) and mp):
            return self.reply(400, b"bad request", ctype="text/plain")
        try:
            os.remove(os.path.join(box_dir(box0), "ph", mp.group(1) + ".bin"))
        except FileNotFoundError:
            pass
        self.reply(200, b"")

    def put_photo(self, box, pid):
        try:
            n = int(self.headers.get("Content-Length") or "-1")
        except ValueError:
            n = -1
        if n < 1 or n > PH_MAX_BYTES:
            return self.reply(413, b"too large", ctype="text/plain")
        body = self.rfile.read(n)
        if len(body) != n:
            return self.reply(400, b"short body", ctype="text/plain")
        d = box_dir(box)
        if not os.path.isdir(d):  # Fotos nur in ein Postfach, das es schon gibt
            return self.reply(409, b"unknown box", ctype="text/plain")
        pd = os.path.join(d, "ph")
        with LOCK:
            os.makedirs(pd, mode=0o700, exist_ok=True)
            names = os.listdir(pd)
            old = time.time() - PH_DAYS * 86400
            for x in names:
                fp = os.path.join(pd, x)
                try:
                    if os.path.getmtime(fp) < old:
                        os.remove(fp)
                except OSError:
                    pass
            if len(names) >= PH_MAX_COUNT and pid + ".bin" not in names:
                return self.reply(507, b"too many photos", ctype="text/plain")
            tmp = os.path.join(pd, pid + ".tmp")
            with open(tmp, "wb") as f:
                f.write(body)
            os.replace(tmp, os.path.join(pd, pid + ".bin"))
        self.reply(200, b"")

    def do_PUT(self):
        box0 = (self.headers.get("X-Box") or "").strip().lower()
        mp = PH_RE.match(self.path.split("?")[0])
        if BOX_RE.match(box0) and mp:
            return self.put_photo(box0, mp.group(1))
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
            if doc == "state":
                snap_write(d)
        self.reply(200, b"", ver=new)


def main():
    os.makedirs(DATA, mode=0o700, exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print(f"zentrale-sync läuft auf {HOST}:{PORT}, Daten in {DATA}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
