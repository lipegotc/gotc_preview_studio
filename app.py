"""Local web application for GOTC preview creation."""

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
import os
from pathlib import Path
import re
from shutil import copyfileobj
import socket
import threading
from urllib.parse import parse_qs, urlsplit
import webbrowser

from catalog import Catalog, EQUIPMENT, LEVELS
from json_viewer import JsonViewer
import snapshots
from workbook import export


PROJECT = Path(__file__).resolve().parent
STATIC = PROJECT / "web"
CATEGORIES = {*EQUIPMENT, "heroes", "decks"}
STATIC_FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
                "/style.css": ("style.css", "text/css"), "/theme.js": ("theme.js", "text/javascript"),
                "/json-viewer.js": ("json-viewer.js", "text/javascript")}
PRIVATE_NETWORKS = tuple(IPv4Network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


class Studio:
    def __init__(self, data, history, *, lan_preview=False, public_origin=None, lan_updates=False):
        self.data = data
        self.history = history
        self.lan_preview = lan_preview
        self.can_update = not lan_preview or lan_updates
        self.report_path = None
        self.report = None
        if lan_preview and public_origin:
            raise ValueError("GOTC_PUBLIC_ORIGIN is available only in the regular loopback app.")
        self.public_origin = https_origin(public_origin) if public_origin else None
        self.public_host = urlsplit(self.public_origin).netloc if self.public_origin else None
        self.lock = threading.Lock()
        self.catalog = None
        self.viewer = None
        self.snapshot_version = None

    def latest_report(self):
        latest = max(self.history.glob("*.json"), default=None)
        if latest != self.report_path:
            self.report = snapshots.report_details(snapshots.read_json(latest), self.history, self.data) if latest else None
            self.report_path = latest
        return self.report

    def current(self):
        try:
            stat = (self.data / "StaticData.json").stat()
            version = (stat.st_ino, stat.st_mtime_ns)
        except FileNotFoundError:
            version = None
        if self.catalog is None or version != self.snapshot_version:
            self.catalog = Catalog(self.data)
            self.viewer = None
            self.snapshot_version = version
        return self.catalog

    def json_viewer(self):
        catalog = self.current()
        if self.viewer is None:
            self.viewer = JsonViewer(self.data, catalog.labels)
        return self.viewer

    def extract(self, payload):
        category = payload.get("category")
        if category not in CATEGORIES:
            raise ValueError("Choose an extraction view.")
        ids = payload.get("ids")
        if not isinstance(ids, str):
            raise ValueError("Enter one or more IDs.")
        tokens = list(dict.fromkeys(token.strip().casefold() for token in ids.split(",") if token.strip()))
        if not tokens or len(tokens) > 20:
            raise ValueError("Enter 1–20 comma-separated IDs.")
        catalog = self.current()
        if category == "heroes":
            return catalog.heroes(tokens)
        if category == "decks":
            return catalog.decks(tokens, payload.get("layout") == "detailed")
        levels = payload.get("levels", [])
        if not isinstance(levels, list) or not levels or any(type(level) is not int or level not in LEVELS for level in levels):
            raise ValueError("Select one or more supported equipment levels: 40, 45, or 50.")
        return catalog.item_search(category, tokens, sorted(set(levels)))


class StudioServer(ThreadingHTTPServer):
    def server_bind(self):
        # Keep Windows from allowing two Studio processes on the same address.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.allow_reuse_address = False
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    def send(self, status, mime, body, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(body)

    def json(self, data, status=HTTPStatus.OK):
        self.send(status, "application/json; charset=utf-8", json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8"))

    def valid_host(self):
        host = self.headers.get("Host", "").lower()
        if self.server.studio.lan_preview:
            return host == f"{self.server.server_address[0]}:{self.server.server_port}"
        return host in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}",
                        self.server.studio.public_host}

    def valid_origin(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        studio = self.server.studio
        host = self.headers.get("Host", "").lower()
        if origin == studio.public_origin:
            # A reverse proxy can preserve the public Host or send its loopback target.
            return True
        return host != studio.public_host and origin == "http://" + host

    def do_GET(self):
        if not self.valid_host():
            self.json({"error": "Open Studio at its local address."}, HTTPStatus.FORBIDDEN)
            return
        target = urlsplit(self.path)
        studio = self.server.studio
        if target.path in STATIC_FILES:
            file, mime = STATIC_FILES[target.path]
            self.send(HTTPStatus.OK, f"{mime}; charset=utf-8", (STATIC / file).read_bytes())
        elif target.path == "/api/status":
            with studio.lock:
                self.json({"path": studio.data.name if studio.lan_preview else str(studio.data),
                           "ready": studio.data.is_dir(), "lanPreview": studio.lan_preview,
                           "canUpdate": studio.can_update,
                           "report": studio.latest_report()})
        elif target.path == "/api/options":
            category = parse_qs(target.query).get("category", [""])[0]
            if category not in CATEGORIES:
                self.json({"error": "Unknown extraction view."}, HTTPStatus.BAD_REQUEST)
                return
            try:
                with studio.lock:
                    self.json({"items": studio.current().options(category)})
            except (ValueError, OSError) as exc:
                self.json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        elif target.path.startswith("/api/json/"):
            try:
                with studio.lock:
                    self.browse_json(studio.json_viewer(), target.path.removeprefix("/api/json/"), parse_qs(target.query))
            except (BrokenPipeError, ConnectionResetError):
                return
            except (ValueError, OSError, RecursionError) as exc:
                self.json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        else:
            self.json({"error": "Page not found."}, HTTPStatus.NOT_FOUND)

    def browse_json(self, viewer, action, query):
        if action == "files":
            self.json({"items": sorted(viewer.files, key=str.casefold)})
            return
        name = query.get("file", [""])[0]
        offset = int(query.get("offset", ["0"])[0])
        if offset < 0:
            raise ValueError("Invalid page offset.")
        if action == "records":
            self.json(viewer.records(name, query.get("q", [""])[0][:200], offset))
            return
        path = json.loads(query.get("path", ["[]"])[0])
        if not isinstance(path, list) or len(path) > 100 or any(type(key) not in (str, int) for key in path):
            raise ValueError("Invalid JSON record path.")
        if action == "node":
            self.json(viewer.node(name, path, offset, raw=query.get("raw") == ["1"]))
        elif action == "raw":
            if "path" in query:
                value = json.dumps(viewer.get(name, path), ensure_ascii=False, indent=2).encode("utf-8")
                self.send(HTTPStatus.OK, "application/json; charset=utf-8", value)
                return
            file = viewer.path(name)
            with file.open("rb") as source:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(file.stat().st_size))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                copyfileobj(source, self.wfile)
        else:
            self.json({"error": "Page not found."}, HTTPStatus.NOT_FOUND)

    def do_POST(self):
        if not self.valid_host() or not self.valid_origin():
            self.json({"error": "Send requests from the local Studio page."}, HTTPStatus.FORBIDDEN)
            return
        studio = self.server.studio
        try:
            length = int(self.headers.get("Content-Length", 0))
            if self.headers.get_content_type() != "application/json" or not 0 < length <= 16384:
                raise ValueError("Expected a small JSON request.")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Expected a JSON object.")
            if self.path == "/api/update":
                if not studio.can_update:
                    self.json({"error": "Start Studio with Start LAN Preview.cmd to run updates over Wi-Fi."}, HTTPStatus.FORBIDDEN)
                    return
                uri = payload.get("uri")
                if not isinstance(uri, str):
                    raise ValueError("Enter the database URI.")
                with studio.lock:
                    report = snapshots.update(studio.data, studio.history, uri)
                    studio.catalog = None
                self.json(report)
            elif self.path in {"/api/preview", "/api/export"}:
                with studio.lock:
                    result = studio.extract(payload)
                if self.path == "/api/preview":
                    self.json(result)
                else:
                    name, book = export(result, payload["category"])
                    self.send(HTTPStatus.OK, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", book, name)
            else:
                self.json({"error": "Page not found."}, HTTPStatus.NOT_FOUND)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)


def https_origin(value):
    parts = urlsplit(value)
    hostname = parts.hostname or ""
    if (parts.scheme != "https" or not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", hostname)
            or parts.username is not None or parts.password is not None or parts.path not in {"", "/"}
            or parts.query or parts.fragment or parts.port == 0):
        raise ValueError("GOTC_PUBLIC_ORIGIN must be a single HTTPS origin, without a path.")
    port = parts.port
    return f"https://{hostname}" + (f":{port}" if port not in (None, 443) else "")


def lan_address(address):
    if address is None:
        # A UDP route lookup identifies the local interface without sending a packet.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
            route.connect(("192.0.2.1", 80))
            address = route.getsockname()[0]
    parsed = IPv4Address(address)
    if not any(parsed in network for network in PRIVATE_NETWORKS):
        raise ValueError("LAN preview needs a private IPv4 address. Pass your Wi-Fi address with --lan-host.")
    return str(parsed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, help="Defaults to 8765 locally or 8766 in LAN preview")
    parser.add_argument("--data", type=Path, default=PROJECT.parent / "json_downloaded")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--lan-preview", action="store_true", help="Serve previews and workbooks over the local network")
    parser.add_argument("--lan-updates", action="store_true", help="Allow database updates in LAN preview")
    parser.add_argument("--lan-host", help="Override the automatically detected private IPv4 address")
    args = parser.parse_args()
    if args.lan_host and not args.lan_preview:
        parser.error("--lan-host requires --lan-preview.")
    if args.lan_updates and not args.lan_preview:
        parser.error("--lan-updates requires --lan-preview.")
    port = args.port if args.port is not None else (8766 if args.lan_preview else 8765)
    try:
        host = lan_address(args.lan_host) if args.lan_preview else "127.0.0.1"
        studio = Studio(args.data.resolve(), PROJECT / "snapshot_history", lan_preview=args.lan_preview,
                        public_origin=os.environ.get("GOTC_PUBLIC_ORIGIN"), lan_updates=args.lan_updates)
        server = StudioServer((host, port), Handler)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    server.studio = studio
    address = f"http://{host}:{server.server_port}"
    if args.lan_preview:
        print(f"Open this address on your phone: {address}", flush=True)
        print("Keep this window open and connect your phone to the same Wi-Fi. Press Ctrl+C to end LAN preview.", flush=True)
    else:
        print(f"GOTC Preview Studio · {address}", flush=True)
    if not args.no_browser and not args.lan_preview:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
