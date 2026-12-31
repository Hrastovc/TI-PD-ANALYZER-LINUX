"""The graphical interface: a small local web server around one capture session.

It listens on loopback by default. Requests are checked against DNS rebinding (Host header) and
cross-site posts (custom header); serving on another address additionally requires a token.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import secrets
import socket
import sys
import threading
import time
import webbrowser
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

from .. import __version__, export, host, pda
from ..device import Analyzer, list_analyzers
from ..libusb import UsbError
from ..session import Session

ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
}
MAX_UPLOAD = 256 << 20
CHUNK = 20000  # measurements per update, so that opening a long capture stays responsive


class Engine:
    """The capture session shared by all browser tabs."""

    def __init__(self, serial: str | None = None, dut: str | None = None):
        self.serial, self.dut = serial, dut
        self.lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.analyzer: dict = {}
        self.stats: dict = {}
        self.error = ""
        self.host: dict = {}
        self.generation = 0
        self._load(Session(None), b"", "")

    def _load(self, s: Session, raw: bytes, name: str):
        self.session, self.raw, self.name = s, bytearray(raw), name
        self.generation += 1

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def open(self, data: bytes, name: str):
        s = pda.load_bytes(data)
        with self.lock:
            if self.running:
                raise ValueError("stop the capture first")
            self.error, self.stats = "", {}
            self._load(s, data, name)

    def start(self, measure: bool = True):
        with self.lock:
            if self.running:
                return
            self.error = ""
            dev = Analyzer(self.serial)
            try:
                self.analyzer = dev.info()
            except Exception:
                dev.close()
                raise
            self._stop.clear()
            self._load(Session(None), b"", time.strftime("usb-c-%Y%m%d-%H%M%S"))
            self._thread = threading.Thread(target=self._run, args=(dev, measure), daemon=True)
            self._thread.start()

    def _run(self, dev: Analyzer, measure: bool):
        s = self.session
        try:
            for batch in dev.capture(self._stop, measure=measure):
                with self.lock:
                    if s.start_time is None:
                        s.start_time, s.wall_start = dev.start_time, time.time()
                        self.raw += pda.start_record(s.wall_start, dev.start_time)
                    s.feed(batch)
                    for r in batch:
                        self.raw += r.raw
                    if dev.stats.overflows and not s.overflowed:
                        s.note_overflow()
                    self.stats = dev.stats.as_dict()
        except UsbError as e:
            self.error = f"Capture ended: {e}"
        finally:
            dev.close()
            with self.lock:
                s.finish()

    def stop(self):
        self._stop.set()
        t = self._thread
        if t:
            t.join(5)

    def inspect_dut(self, target: str | None):
        """target None means this computer."""
        h = host.collect(target)
        with self.lock:
            host.correlate(self.session, h)
            self.host = {"target": h.target, "groups": host.groups(h), "at": time.time()}

    def update(self, gen: int, ev: int, vit: int) -> dict:
        """Everything a client that has seen `ev` events and `vit` measurements is missing."""
        with self.lock:
            s = self.session
            out: dict = {"gen": self.generation}
            if gen != self.generation:
                ev = vit = 0
            end = len(s.events)
            # Whether a message was acknowledged is known a moment later; hold it back until then.
            pending = s._pending_ack
            if self.running and pending and s.end - pending.t < 0.02:
                end = min(end, pending.index)
            if end > ev:
                out["events"] = [e.as_json() for e in s.events[ev:end]]
            if len(s.vit_t) > vit:
                out["vitals"] = [
                    [round(t, 4), v.vbus_mv, v.vbus_ma, v.cc1_mv, v.cc2_mv, v.cc2_plug_mv]
                    for t, v in zip(s.vit_t[vit : vit + CHUNK], s.vitals[vit : vit + CHUNK])
                ]
            out["status"] = {
                "running": self.running,
                "error": self.error,
                "name": self.name,
                "wall": s.wall_start,
                "analyzer": self.analyzer,
                "stats": self.stats,
                "dut": self.dut,
                "host": self.host,
            }
            out["state"] = s.state()
            out["findings"] = [f.as_json() for f in s.ranked()]
            return out


class Handler(BaseHTTPRequestHandler):
    server_version, protocol_version = f"tipd/{__version__}", "HTTP/1.1"
    server: Server

    def log_message(self, *args):
        pass

    # ---- plumbing ----

    def _send(self, body: bytes | str | dict, ctype: str = "application/json", code: int = 200, headers=()):
        if isinstance(body, dict):
            body = json.dumps(body, separators=(",", ":"))
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
        )
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self, query: dict) -> bool:
        if self.server.token is None:
            name = (urlsplit("//" + self.headers.get("Host", "")).hostname or "").lower()
            if name in ("localhost", "127.0.0.1", "::1"):
                return True
            self._send({"error": "unexpected Host header"}, code=403)
            return False
        jar = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        given = query.get("token", [""])[0] or (jar["tipd"].value if "tipd" in jar else "")
        if hmac.compare_digest(given.encode(), self.server.token.encode()):
            return True
        self._send({"error": "open the address that tipd printed, including its token"}, code=403)
        return False

    def do_GET(self):
        url = urlsplit(self.path)
        q = parse_qs(url.query)
        if not self._allowed(q):
            return
        eng = self.server.engine
        try:
            if url.path in ASSETS:
                name, ctype = ASSETS[url.path]
                extra = (
                    [("Set-Cookie", f"tipd={self.server.token}; HttpOnly; SameSite=Strict; Path=/")]
                    if self.server.token and "token" in q
                    else []
                )
                self._send(resources.files(__package__).joinpath(name).read_bytes(), ctype, headers=extra)
            elif url.path == "/api/stream":
                self._stream()
            elif url.path == "/api/event":
                with eng.lock:
                    self._send(eng.session.events[int(q["i"][0])].as_json(detail=True))
            elif url.path == "/api/save":
                self._save(q.get("format", ["pda"])[0])
            else:
                self._send({"error": "not found"}, code=404)
        except (KeyError, ValueError, IndexError):
            self._send({"error": "bad request"}, code=400)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def _save(self, fmt: str):
        eng = self.server.engine
        with eng.lock:
            s, groups = eng.session, eng.host.get("groups")
            body, ctype = {
                "pda": lambda: (bytes(eng.raw), "application/octet-stream"),
                "jsonl": lambda: (export.jsonl(s), "application/x-ndjson"),
                "csv": lambda: (export.measurements_csv(s), "text/csv"),
                "html": lambda: (export.report_html(s, groups), "text/html"),
                "md": lambda: (export.report_markdown(s, groups), "text/markdown"),
            }[fmt]()
            name = Path(eng.name or "capture").stem
        self._send(body, ctype, headers=[("Content-Disposition", f"attachment; filename*=UTF-8''{quote(name)}.{fmt}")])

    def _stream(self):
        """Server-sent events: a full picture first, then whatever is new."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        gen = ev = vit = 0
        last, beat = "", 0.0
        while not self.server.closing.is_set():
            d = self.server.engine.update(gen, ev, vit)
            if d["gen"] != gen:
                gen, ev, vit = d["gen"], 0, 0
            ev += len(d.get("events", ()))
            vit += len(d.get("vitals", ()))
            text = json.dumps(d, separators=(",", ":"))
            now = time.monotonic()
            if text != last or now - beat > 5:
                self.wfile.write(f"data: {text}\n\n".encode())
                self.wfile.flush()
                last, beat = text, now
            if len(d.get("vitals", ())) < CHUNK:
                self.server.closing.wait(0.1)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            self.close_connection = True
            self._send({"error": "file too large"}, code=413)
            return
        body = self.rfile.read(length)
        url = urlsplit(self.path)
        q = parse_qs(url.query)
        if not self._allowed(q):
            return
        if self.headers.get("X-Tipd") != "1":  # browsers cannot add this across origins
            self._send({"error": "missing X-Tipd header"}, code=403)
            return
        eng = self.server.engine
        try:
            if url.path == "/api/start":
                eng.start(q.get("measure", ["1"])[0] != "0")
            elif url.path == "/api/stop":
                eng.stop()
            elif url.path == "/api/open":
                eng.open(body, q.get("name", ["capture"])[0])
            elif url.path == "/api/dut":
                eng.inspect_dut(eng.dut)
            else:
                self._send({"error": "not found"}, code=404)
                return
            self._send({"ok": True})
        except (UsbError, ValueError, RuntimeError) as e:
            self._send({"error": str(e)}, code=409)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: str, port: int, engine: Engine):
        ip = ipaddress.ip_address("127.0.0.1" if address == "localhost" else address)
        self.address_family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        self.engine = engine
        self.token = None if ip.is_loopback else secrets.token_urlsafe(16)
        self.closing = threading.Event()
        super().__init__((str(ip), port), Handler)
        shown = socket.gethostname() if ip.is_unspecified else f"[{ip}]" if ip.version == 6 else str(ip)
        self.url = f"http://{shown}:{self.server_address[1]}/" + (f"?token={self.token}" if self.token else "")


def serve(a) -> int:
    eng = Engine(a.serial, a.dut)
    if a.file:
        eng.open(Path(a.file).read_bytes(), Path(a.file).name)
    elif list_analyzers():
        try:
            eng.start()
        except UsbError as e:
            eng.error = str(e)
    else:
        eng.error = "No analyzer is connected. Connect one and press Record, or open a capture file."
    srv = Server(a.listen, a.port, eng)
    print(f"tipd is running at {srv.url}  (Ctrl-C to quit)")
    if srv.token:
        print("Anyone with this address can control the analyzer; the connection is not encrypted.", file=sys.stderr)
    if not a.no_browser and not srv.token:
        threading.Thread(target=webbrowser.open, args=(srv.url,), daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.closing.set()
        eng.stop()
        srv.server_close()
    return 0
