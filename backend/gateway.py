from __future__ import annotations

import http.client
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from medplat.config import service_port

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
API = ROOT / "api"

API_ROUTES = {
    "/api/v1/auth": "auth",
    "/.well-known": "auth",
    "/api/v1/patients": "auth",
    "/api/v1/admin/medications": "medication",
    "/api/v1/admin/medication-requests": "medication",
    "/api/v1/medications": "medication",
    "/api/v1/medication-requests": "medication",
    "/api/v1/admin/pharmacies": "pharmacy",
    "/api/v1/pharmacies": "pharmacy",
    "/api/v1/inventory": "pharmacy",
    "/api/v1/pharmacy/orders": "orders",
    "/api/v1/orders": "orders",
    "/api/v1/conversations": "orders",
    "/api/v1/health": "health",
    "/api/v1/notifications": "notification",
}

PAGE_ROUTES = {
    "/": "common/start",
    "/login": "common/login",
    "/notifications": "common/notifications",
    "/register": "common/register",
    "/patient": "patient/dashboard",
    "/patient/medications": "patient/my-medications",
    "/patient/messages": "patient/messages",
    "/patient/orders": "patient/orders",
    "/patient/profile": "patient/profile",
    "/patient/search": "patient/search",
    "/pharmacy/inventory": "pharmacy/inventory",
    "/pharmacy/messages": "pharmacy/messages",
    "/pharmacy/orders": "pharmacy/orders",
    "/pharmacy/profile": "pharmacy/profile",
    "/pharmacy/requests": "pharmacy/medication-requests",
    "/admin/medications": "admin/medication-catalog",
    "/admin/patients": "admin/patients",
    "/admin/pharmacies": "admin/pharmacies",
    "/admin/requests": "admin/medication-requests",
}

DETAIL_ROUTES = {
    "/patient/orders": "patient/order-details",
    "/patient/pharmacies": "patient/pharmacy-details",
    "/patient/medications": "patient/my-medications",
    "/pharmacy/orders": "pharmacy/order-details",
    "/admin/pharmacies": "admin/pharmacy-details",
}

FILE_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".png": "image/png",
}

HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}
API_TIMEOUT_SECONDS = 60
MAX_REQUEST_BYTES = 24 * 1024 * 1024


def frontend_config() -> bytes:
    routing = os.getenv("ROUTING_URL")
    config = {
        "currency": (os.getenv("INVENTORY_CURRENCY") or "SYP").strip().upper(),
        "routing_url": "https://router.project-osrm.org" if routing is None else routing.strip(),
        "map_tiles_url": (os.getenv("MAP_TILES_URL") or "").strip(),
        "map_tiles_attribution": (os.getenv("MAP_TILES_ATTRIBUTION") or "").strip(),
    }
    return json.dumps(config, ensure_ascii=False).encode()


def find_page(path: str) -> Path | None:
    route = path.rstrip("/") or "/"
    folder = PAGE_ROUTES.get(route)
    if not folder:
        parent, _, item_id = route.rpartition("/")
        if item_id:
            folder = DETAIL_ROUTES.get(parent)
    if not folder:
        return None
    directory = FRONTEND / folder
    page = directory / f"{directory.name}.html"
    return page if page.is_file() else None


def find_static_file(path: str) -> Path | None:
    if path == "/favicon.svg":
        return FRONTEND / "favicon.svg"
    if path.startswith("/assets/"):
        root, relative = FRONTEND, path.removeprefix("/assets/")
    elif path.startswith("/api/") and path.endswith(".js"):
        root, relative = API, path.removeprefix("/api/")
    else:
        return None
    file = (root / relative).resolve()
    if root.resolve() not in file.parents or file.suffix not in FILE_TYPES or not file.is_file():
        return None
    return file


def find_api_service(path: str) -> str | None:
    for prefix, service in API_ROUTES.items():
        if path == prefix or path.startswith(prefix + "/"):
            return service
    return None


class Gateway(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "medplat-web"


    def _send(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_file(self, file: Path, status: int = 200) -> None:
        self._send(status, file.read_bytes(), FILE_TYPES[file.suffix], {"Cache-Control": "no-store"})

    def _send_api_error(self, status: int, code: str, message: str) -> None:
        body = json.dumps({"error": {"code": code, "message": message}}, ensure_ascii=False).encode()
        self._send(status, body, "application/json")


    def _handle_request(self) -> None:
        path = urlsplit(self.path).path
        service = find_api_service(path)
        if service:
            self._forward_api_request(service)
            return
        if self.command not in ("GET", "HEAD"):
            self._send(405, b"", "text/plain")
            return
        if path == "/config.json":
            self._send(200, frontend_config(), "application/json", {"Cache-Control": "no-store"})
            return
        file = find_static_file(path) or find_page(path)
        if file:
            self._send_file(file)
        else:
            self._send_file(FRONTEND / "common/page-not-found/page-not-found.html", status=404)

    def _forward_api_request(self, service: str) -> None:
        raw_length = self.headers.get("Content-Length", "0")
        if not raw_length.isdecimal():
            self.close_connection = True
            self._send_api_error(400, "INVALID_REQUEST", "حجم الطلب غير صالح.")
            return
        if len(raw_length) > 8 or int(raw_length) > MAX_REQUEST_BYTES:
            self.close_connection = True
            self._send_api_error(413, "REQUEST_TOO_LARGE", "حجم الطلب أكبر من المسموح.")
            return
        length = int(raw_length)
        body = self.rfile.read(length) if length else None
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["X-Forwarded-For"] = self.client_address[0]
        connection = http.client.HTTPConnection("127.0.0.1", service_port(service), timeout=API_TIMEOUT_SECONDS)
        try:
            connection.request(self.command, self.path, body=body, headers=headers)
            response = connection.getresponse()
            data = response.read()
        except (OSError, http.client.HTTPException) as exc:
            self.log_message("%s %s → %s: %s", self.command, urlsplit(self.path).path, service, exc)
            timeout = isinstance(exc, TimeoutError)
            self._send_api_error(
                504 if timeout else 502, "SERVICE_UNAVAILABLE",
                f"خدمة {service} تأخرت في الرد." if timeout else f"خدمة {service} لا تعمل الآن.",
            )
            return
        finally:
            connection.close()
        self.send_response(response.status, response.reason)
        for name, value in response.getheaders():
            if name.lower() not in HOP_BY_HOP and name.lower() != "content-length":
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _handle_request

    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        if str(code).startswith("5"):
            self.log_message('"%s" %s', urlsplit(self.path).path, code)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = sys.platform != "win32"

    def handle_error(self, request, client_address) -> None:
        if isinstance(sys.exc_info()[1], ConnectionError):
            return
        super().handle_error(request, client_address)
