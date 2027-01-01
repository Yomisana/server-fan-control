# SPDX-License-Identifier: Apache-2.0
"""The API: local mode, login, sessions, the server list, saved passwords and stopping."""
import json
import os
import socket
import ssl
import stat
import threading
import time
import unittest

from helpers import AUTO, Case, Client
from rackbreeze import brand
from rackbreeze import login as login_module
from rackbreeze import store as store_module
from rackbreeze.hub import Hub
from rackbreeze.login import Login
from rackbreeze.store import LocalStore, ServerStore
from rackbreeze.web import certificate, is_private, make_server

PASSWORD = "correct horse battery"
store_module.ROUNDS = 1000  # keeps the tests fast


class Local(Case):
    def test_key_host_and_api(self):
        port, log = self.bmc()
        store = LocalStore(os.path.join(self.tmp, "hosts.json"))
        c = Client(self, Hub(store, folder=self.tmp, port=port, ssh_port=1))
        self.assertEqual(c("GET", "/", X_Fan_Key=None)[0], 401)
        self.assertEqual(c("GET", "/?k=" + c.key, X_Fan_Key=None)[0], 200)
        self.assertEqual(c("GET", "/?k=" + c.key, Host="evil.example")[0], 403)
        self.assertEqual(c("GET", "/api/state", X_Fan_Key=None)[0], 401)
        body = {"ip": "127.0.0.1", "user": "root", "password": "test-pass", "remember": True}
        for bad in ({"ip": "example.com"}, {"ip": None}, {"user": ""}, {"user": "a\nb"}, {"password": ""}, {"password": "a\nb"}, {"password": 5}):
            self.assertEqual(c("POST", "/api/connect", dict(body, **bad))[0], 409, bad)
        status, r = c("POST", "/api/connect", dict(body, password="nope"))
        self.assertEqual(status, 502)
        self.assertIn("refused this user name and password", r["error"])
        self.assertEqual(c("GET", "/api/state")[1]["hosts"], [])
        self.assertIn("不接受這組帳號和密碼", c("POST", "/api/connect", dict(body, password="nope"), X_Fan_Lang="zh")[1]["error"])
        status, r = c("POST", "/api/connect", body)
        self.assertEqual(status, 200)
        host = r["host"]
        self.assertEqual(c("POST", "/api/connect", body)[0], 409)  # already in the list
        for headers in ({"X_Fan_Key": None}, {"X_Fan_Key": "x"}):
            self.assertEqual(c("POST", "/api/auto", {"host": host}, **headers)[0], 401)
        for headers in ({"Host": "evil.example"}, {"Origin": "http://evil.example"}, {"Content_Type": "text/plain"}, {"Sec_Fetch_Site": "cross-site"}):
            self.assertEqual(c("POST", "/api/auto", {"host": host}, **headers)[0], 403, headers)
        self.assertEqual(self.control(log), [])
        self.assertEqual(c("POST", "/api/fixed", {"host": host, "percent": 40})[0], 409)
        for bad in (99, -1, True, "0", None):
            self.assertEqual(c("POST", "/api/auto", {"host": bad})[0], 409, bad)
        self.assertEqual(c("POST", "/api/auto", {"host": host})[0], 200)
        for bad in ({"percent": 400}, {"percent": "40"}, {}):
            self.assertEqual(c("POST", "/api/fixed", dict(bad, host=host))[0], 400, bad)
        for bad in ("[]", "nonsense"):
            self.assertEqual(c("POST", "/api/fixed", bad)[0], 400, bad)
        self.assertEqual(self.control(log), [AUTO])
        self.assertEqual(c("POST", "/api/fixed", {"host": host, "percent": 40})[0], 200)
        s = c("GET", "/api/state?host=%d&since=0" % host)[1]
        self.assertEqual((s["detail"]["mode"], s["detail"]["percent"], s["can_remember"]), ("fixed", 40, False))
        self.assertNotIn("test-pass", json.dumps(s))
        self.assertEqual(c("POST", "/api/remove", {"host": host})[0], 409)  # still fixed
        with open(store.path) as f:
            self.assertEqual(json.load(f), {"hosts": [{"ip": "127.0.0.1", "user": "root"}]})
        self.assertEqual(stat.S_IMODE(os.stat(store.path).st_mode), 0o600)
        self.assertEqual(c("POST", "/api/auto", {"host": host})[0], 200)
        self.assertEqual(c("POST", "/api/remove", {"host": host})[0], 200)
        self.assertEqual(LocalStore(store.path).hosts(), [])

    def test_two_servers_are_separate(self):
        port, log = self.bmc()
        self.run_simulator("fakebmc.py", "--profile", "supermicro", "--port", port, "--address", "127.0.0.2", "--log", os.path.join(self.tmp, "second"))
        time.sleep(1.5)
        c = Client(self, Hub(LocalStore(os.path.join(self.tmp, "hosts.json")), folder=self.tmp, port=port, ssh_port=1))
        one, two = (c("POST", "/api/connect", {"ip": ip, "user": "root", "password": "test-pass"})[1]["host"] for ip in ("127.0.0.1", "127.0.0.2"))
        self.assertEqual(c("POST", "/api/auto", {"host": two})[0], 409)
        self.assertEqual(c("POST", "/api/auto", {"host": one})[0], 200)
        s = c("GET", "/api/state?host=%d" % two)[1]
        self.assertEqual(s["detail"]["vendor"], "Supermicro")
        self.assertEqual([(h["vendor"], h["mode"]) for h in s["hosts"]], [("Dell", "auto"), ("Supermicro", "unknown")])
        self.assertEqual(self.control(os.path.join(self.tmp, "second")), [])


class Hosted(Case):
    def start(self, port=1):
        self.store = ServerStore(os.path.join(self.tmp, "data"))
        self.login = Login(self.store)
        self.hub = Hub(self.store, folder=self.tmp, keep_days=30, port=port, ssh_port=1)
        return Client(self, self.hub, self.login)

    def sign_in(self, c, path="/api/login", **body):
        status, r = c("POST", path, dict({"password": PASSWORD}, **body), X_Fan_Key=None)
        if status == 200:
            c.key = c("GET", "/api/session")[1]["key"]
        return status, r

    def test_setup_login_logout(self):
        c = self.start()
        self.assertEqual(c("GET", "/")[0], 200)
        self.assertEqual(c("GET", "/api/session")[1], {"state": "setup", "key": None})
        self.assertEqual(c("GET", "/api/state")[0], 401)
        self.assertEqual(self.sign_in(c)[0], 409)  # nothing is set up yet
        self.assertEqual(self.sign_in(c, "/api/setup", code="AAAA-AAAA-AAAA")[0], 409)
        self.assertEqual(self.sign_in(c, "/api/setup", code=self.login.code, password="short")[0], 409)
        self.assertEqual(c("POST", "/api/setup", {"code": self.login.code, "password": PASSWORD}, Origin="http://evil.example")[0], 403)
        code = self.login.code
        self.assertEqual(self.sign_in(c, "/api/setup", code=code.lower())[0], 200)
        self.assertIn("HttpOnly; SameSite=Strict", c.set_cookie)
        self.assertEqual(c("GET", "/api/state")[0], 200)
        self.assertEqual(c("GET", "/api/state", X_Fan_Key="x")[0], 401)  # the cookie alone is not enough
        self.assertEqual(c("GET", "/api/state", Cookie=None)[0], 401)
        self.assertEqual(self.sign_in(c, "/api/setup", code=code)[0], 409)  # only once
        old = c.cookie, c.key
        self.assertEqual(c("POST", "/api/logout", {})[0], 200)
        self.assertEqual(c("GET", "/api/state", Cookie=old[0], X_Fan_Key=old[1])[0], 401)
        self.assertEqual(c("GET", "/api/session")[1]["state"], "login")
        self.assertEqual(self.sign_in(c, password="wrong password")[0], 409)
        self.assertEqual(self.sign_in(c)[0], 200)
        with open(self.store.path) as f:
            self.assertNotIn(PASSWORD, f.read())
        self.assertEqual(stat.S_IMODE(os.stat(self.store.path).st_mode), 0o600)

    def test_page_shows_the_name_and_logo(self):
        page = self.start()("GET", "/")[1]
        self.assertIn("<title>%s</title>" % brand.NAME, page)
        self.assertEqual(page.count(brand.LOGO), 2)  # the list and the login
        self.assertIn('<link rel="icon" href="data:image/svg+xml,%3Csvg', page)
        self.assertNotRegex(page, "__[A-Z]+__")

    def test_data_from_before_the_new_name_is_kept(self):
        c = self.start()
        self.sign_in(c, "/api/setup", code=self.login.code)
        self.store.put("192.0.2.1", "root", "test-pass")
        new, old = os.path.join(self.tmp, "data", "rackbreeze.json"), os.path.join(self.tmp, "data", "fanctl.json")
        os.rename(new, old)
        c = self.start()
        self.assertEqual(self.store.hosts(), [{"ip": "192.0.2.1", "user": "root", "saved": True}])
        self.assertEqual(self.sign_in(c)[0], 200)
        self.assertFalse(os.path.exists(old))

    def test_guessing_is_slowed_down(self):
        c = self.start()
        self.store.set_login(PASSWORD)
        self.login.code = None
        for _ in range(login_module.TRIES):
            self.assertIn("Wrong", self.sign_in(c, password="wrong password")[1]["error"])
        self.assertIn("Too many", self.sign_in(c)[1]["error"])  # even the right one has to wait
        self.login.wrong["127.0.0.1"] = (0, time.time() - 1)
        self.assertEqual(self.sign_in(c)[0], 200)

    def test_sessions_end(self):
        c = self.start()
        self.store.set_login(PASSWORD)
        self.login.code = None
        self.sign_in(c)
        s = next(iter(self.login.sessions.values()))
        s["seen"] -= login_module.IDLE + 1
        self.assertEqual(c("GET", "/api/state")[0], 401)

    def test_saved_password_needs_a_login_after_a_restart(self):
        port, _ = self.bmc()
        c = self.start(port)
        self.sign_in(c, "/api/setup", code=self.login.code)
        host = c("POST", "/api/connect", {"ip": "127.0.0.1", "user": "root", "password": "test-pass", "remember": True})[1]["host"]
        with open(self.store.path) as f:
            text = f.read()
        self.assertIn("secret", text)
        self.assertNotIn("test-pass", text)
        self.assertNotIn("test-pass", json.dumps(c("GET", "/api/state?host=%d" % host)[1]))
        self.hub.close()

        c = self.start(port)  # restart
        self.assertIsNone(self.store.password("127.0.0.1"))
        self.assertEqual(self.sign_in(c, password="wrong password")[0], 409)
        self.assertIsNone(self.store.password("127.0.0.1"))
        self.assertEqual([h["connected"] for h in self.hub.overview()], [False])
        self.assertEqual(self.sign_in(c)[0], 200)
        for _ in range(40):
            if self.hub.monitors():
                break
            time.sleep(.25)
        self.assertEqual([h["connected"] for h in c("GET", "/api/state")[1]["hosts"]], [True])

    def test_password_is_not_kept_unless_asked(self):
        port, _ = self.bmc()
        c = self.start(port)
        self.sign_in(c, "/api/setup", code=self.login.code)
        for remember in (False, None, "yes", 1):
            host = c("POST", "/api/connect", {"ip": "127.0.0.1", "user": "root", "password": "test-pass", "remember": remember})[1]["host"]
            with open(self.store.path) as f:
                self.assertEqual(json.load(f)["hosts"], [{"ip": "127.0.0.1", "user": ""}])
            self.assertEqual(c("POST", "/api/remove", {"host": host})[0], 200)

    def test_new_login_password_drops_saved_ones(self):
        s = ServerStore(self.tmp)
        s.set_login(PASSWORD)
        s.put("10.0.0.1", "root", "abc")
        self.assertEqual(s.password("10.0.0.1"), "abc")
        s.set_login("another password")
        self.assertIsNone(s.password("10.0.0.1"))

    def test_stop_puts_fixed_fans_on_automatic(self):
        port, log = self.bmc()
        c = self.start(port)
        self.sign_in(c, "/api/setup", code=self.login.code)
        host = c("POST", "/api/connect", {"ip": "127.0.0.1", "user": "root", "password": "test-pass"})[1]["host"]
        self.assertEqual(self.hub.restore_all(), [])  # nothing was changed, so nothing is sent
        self.assertEqual(self.control(log), [])
        c("POST", "/api/auto", {"host": host})
        c("POST", "/api/fixed", {"host": host, "percent": 30})
        self.assertEqual(self.hub.restore_all(), [("127.0.0.1", None)])
        self.assertEqual(self.control(log)[-1], AUTO)

    def test_private_addresses_only(self):
        for a in ("127.0.0.1", "10.1.2.3", "172.17.0.1", "192.168.1.5", "169.254.1.1", "100.100.1.1", "::1", "fe80::1%eth0", "fd00::1", "::ffff:192.168.1.5"):
            self.assertTrue(is_private(a), a)
        for a in ("8.8.8.8", "100.128.0.1", "172.32.0.1", "2606:4700::1111", "::ffff:8.8.8.8"):
            self.assertFalse(is_private(a), a)

    def test_https(self):
        store = ServerStore(self.tmp)
        files = certificate(self.tmp)
        self.assertEqual(stat.S_IMODE(os.stat(files[1]).st_mode), 0o600)
        server, _ = make_server(Hub(store, folder=self.tmp), Login(store), ("127.0.0.1", 0), files)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]

        def get(sock):
            sock.sendall(b"GET /api/session HTTP/1.1\r\nHost: fans.lan:%d\r\n\r\n" % port)
            data = b""
            while True:
                part = sock.recv(4096)
                if not part:
                    return data
                data += part
        context = ssl.create_default_context(cafile=files[0])
        context.check_hostname = False
        with context.wrap_socket(socket.create_connection(("127.0.0.1", port), 5)) as s:
            self.assertIn(b'"setup"', get(s))
        with socket.create_connection(("127.0.0.1", port), 5) as s:
            self.assertIn(b"Location: https://fans.lan:%d/\r\n" % port, get(s))


if __name__ == "__main__":
    unittest.main()
