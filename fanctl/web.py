# SPDX-License-Identifier: Apache-2.0
"""The web page and its API.

Local mode listens on 127.0.0.1 and needs the random key that is made at every start.
Self-hosted mode needs a login, and answers private network addresses only.
"""
import hmac
import ipaddress
import json
import os
import pkgutil
import re
import secrets
import socket
import ssl
import subprocess
import sys
import traceback
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from . import brand
from .i18n import LANGS, Problem, Refused, T, message_of

TAILSCALE = ipaddress.ip_network("100.64.0.0/10")  # shared address space, used by Tailscale and similar


def is_private(address):
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in TAILSCALE)


def certificate(folder):
    """A self-signed certificate, made on the first start."""
    cert, key = os.path.join(folder, "cert.pem"), os.path.join(folder, "key.pem")
    if not (os.path.exists(cert) and os.path.exists(key)):
        old = os.umask(0o077)
        try:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                            "-days", "3650", "-subj", "/CN=server-fan-control", "-keyout", key, "-out", cert],
                           check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        finally:
            os.umask(old)
    return cert, key


class Server(ThreadingHTTPServer):
    daemon_threads = True
    tls = None

    def finish_request(self, request, client):
        request.settimeout(20)
        if self.tls is None:
            return super().finish_request(request, client)
        first = request.recv(2048, socket.MSG_PEEK)
        if first[:1] != b"\x16":  # not TLS: someone typed http://, so send them to https://
            host = re.search(rb"\r\nHost: *([\w.:\[\]-]+)\r\n", first, re.I)
            if host:
                request.sendall(b"HTTP/1.1 301 Moved Permanently\r\nLocation: https://" + host.group(1) + b"/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return None
        with self.tls.wrap_socket(request, server_side=True) as secure:
            super().finish_request(secure, client)

    def handle_error(self, request, client):
        # Dropped connections and refused certificates are normal here
        if not isinstance(sys.exc_info()[1], (OSError, ssl.SSLError)):
            traceback.print_exc()


def make_server(hub, login=None, address=("127.0.0.1", 0), tls_files=None):
    """Return (server, key). The key is None in self-hosted mode."""
    key = None if login else secrets.token_urlsafe(24)
    page = pkgutil.get_data(__package__, "page.html").decode("utf-8")
    icon = '<link rel="icon" href="data:image/svg+xml,%s">' % quote(brand.LOGO) if brand.LOGO else ""
    for k, v in (("__ICON__", icon), ("__LOGO__", brand.LOGO), ("__NAME__", json.dumps(brand.NAME, ensure_ascii=False))):
        page = page.replace(k, v)
    cookie = "__Host-fanctl" if tls_files else "fanctl"

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "fanctl", ""

        def log_message(self, *a):
            pass

        def answer(self, code, body, kind="application/json; charset=utf-8", extra=()):
            if not isinstance(body, str):
                lang = self.headers.get("X-Fan-Lang")
                lang = lang if lang in LANGS else "en"
                body = json.dumps(body, ensure_ascii=False, default=lambda x: x.render(lang))
            data = body.encode("utf-8")
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                         ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                         ("X-Frame-Options", "DENY"), ("Cross-Origin-Resource-Policy", "same-origin")) + tuple(extra):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def token(self):
            try:
                c = SimpleCookie(self.headers.get("Cookie", "")).get(cookie)
            except CookieError:
                return ""
            return c.value if c else ""

        def give_cookie(self, token, age):
            return [("Set-Cookie", "%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict%s"
                     % (cookie, token, age, "; Secure" if tls_files else ""))]

        def welcome(self):
            """Whether this client may talk to us at all."""
            if login:
                return is_private(self.client_address[0])
            # The Host check stops a website whose name was pointed at 127.0.0.1
            return self.headers.get("Host") in ("%s:%d" % (n, self.server.server_address[1]) for n in ("127.0.0.1", "localhost"))

        def same_site(self):
            """Whether a POST comes from our own page. Other sites can't send this content type without asking first."""
            origin = self.headers.get("Origin")
            return ((origin is None or urlsplit(origin).netloc == self.headers.get("Host"))
                    and self.headers.get("Sec-Fetch-Site", "same-origin") in ("same-origin", "none")
                    and self.headers.get("Content-Type", "").split(";")[0].strip() == "application/json")

        def signed_in(self, given):
            s = login.session(self.token()) if login else None
            want = s["csrf"] if s else key
            return want is not None and hmac.compare_digest((given or "").encode(), want.encode())

        def do_GET(self):
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if not self.welcome():
                return self.answer(403, {"error": T("只接受內部網路的連線。", "Only private network addresses are accepted.")})
            if u.path == "/" and (login or self.signed_in(q.get("k"))):
                nonce = secrets.token_urlsafe(12)
                csp = ("default-src 'none'; script-src 'nonce-%s'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; "
                       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'" % nonce)
                return self.answer(200, page.replace("__NONCE__", nonce).replace("__MODE__", "server" if login else "local"),
                                   "text/html; charset=utf-8", [("Content-Security-Policy", csp)])
            if u.path == "/api/session" and login:
                s = login.session(self.token())
                return self.answer(200, {"state": "ok" if s else "setup" if login.code else "login", "key": s and s["csrf"]})
            if not self.signed_in(self.headers.get("X-Fan-Key")):
                return self.answer(401, {"error": T("請先登入。", "Log in first.") if login else
                                         T("請用終端機印出來的網址開啟。", "Open the address that was printed in the terminal.")})
            if u.path != "/api/state":
                return self.answer(404, {"error": "not found"})
            detail = None
            if q.get("host", "").isdigit():
                try:
                    detail = hub.monitor(int(q["host"])).state(int(q["since"]) if q.get("since", "").isdigit() else 0)
                except Refused:
                    pass
            self.answer(200, {"hosts": hub.overview(), "detail": detail, "can_remember": hub.store.can_remember,
                              "stop_note": hub.stop_note})

        def do_POST(self):
            size = self.headers.get("Content-Length", "")
            body = self.rfile.read(int(size)) if size.isdigit() and int(size) <= 4000 else b""
            if not self.welcome() or not self.same_site():
                return self.answer(403, {"error": T("這個請求不是從這個工具的網頁送出的。", "This request did not come from the tool's own page.")})
            try:
                data = json.loads(body or b"{}")
                if not isinstance(data, dict):
                    raise ValueError
                client = self.client_address[0]
                if login and self.path in ("/api/setup", "/api/login"):
                    token = (login.setup(client, data.get("code"), data.get("password")) if self.path == "/api/setup"
                             else login.login(client, data.get("password")))
                    hub.connect_saved()
                    return self.answer(200, {"ok": True}, extra=self.give_cookie(token, 7 * 24 * 3600))
                if not self.signed_in(self.headers.get("X-Fan-Key")):
                    return self.answer(401, {"error": T("請先登入。", "Log in first.")})
                if self.path == "/api/logout" and login:
                    login.logout(self.token())
                    return self.answer(200, {"ok": True}, extra=self.give_cookie("", 0))
                if self.path == "/api/connect":
                    host = hub.connect(data.get("ip"), data.get("user"), data.get("password"), data.get("remember") is True)
                    return self.answer(200, {"ok": True, "host": host})
                if self.path == "/api/remove":
                    hub.remove(data.get("host"))
                elif self.path == "/api/refresh":
                    hub.refresh(data.get("host"))
                elif self.path == "/api/auto":
                    hub.monitor(data.get("host")).set_auto()
                elif self.path == "/api/fixed":
                    hub.monitor(data.get("host")).set_fixed(data.get("percent"))
                else:
                    return self.answer(404, {"error": "not found"})
            except Refused as e:
                return self.answer(409, {"error": e.message})
            except Problem as e:
                return self.answer(502, {"error": message_of(e)})
            except ValueError:
                return self.answer(400, {"error": T("輸入的內容不對。", "The input is not valid.")})
            self.answer(200, {"ok": True})

    server = Server(address, Handler)
    if tls_files:
        server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.tls.load_cert_chain(*tls_files)
    return server, key
