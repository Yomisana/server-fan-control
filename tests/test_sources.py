# SPDX-License-Identifier: Apache-2.0
"""Passwords from files and from 1Password, and what happens when a server refuses one."""
import json
import os
import time
import unittest
from unittest import mock

from helpers import AUTO, Case, Client
from rackbreeze import cli, hub as hub_module, sources
from rackbreeze.hub import Hub
from rackbreeze.i18n import Problem
from rackbreeze.ipmi import Ipmi, IpmiError, Rejected
from rackbreeze.login import Login
from rackbreeze.store import LocalStore, ServerStore

FAKE_OP = """#!/bin/sh
echo "$@" >> %(log)s
[ "$OP_SERVICE_ACCOUNT_TOKEN" = "ops_test-token" ] || { echo "[ERROR] 2027/01/01 00:00:00 no account" >&2; exit 1; }
[ "$3" = "op://Servers/R720/username" ] && { printf root; exit 0; }
[ "$3" = "op://Servers/R720/password" ] || { echo "[ERROR] 2027/01/01 00:00:00 isn't an item" >&2; exit 1; }
printf %%s "$(cat %(password)s)"
"""


def wait_for(test, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(.1)
    return False


class Sources(Case):
    def setUp(self):
        super().setUp()
        self.secret = self.write("r720", "test-pass\n")
        self.sign_ins, self.users = [], []
        real = Ipmi.run

        def run(ipmi, *args, **kw):
            self.sign_ins.append(ipmi._password)
            self.users.append(ipmi.user)
            return real(ipmi, *args, **kw)
        for p in (mock.patch.object(Ipmi, "run", run), mock.patch.object(hub_module, "FIRST", .3), mock.patch.object(hub_module, "LONGEST", .6),
                  mock.patch.object(hub_module, "SILENT", 2)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, name, text, mode=0o600):
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            f.write(text)
        os.chmod(path, mode)
        return path

    def fake_op(self, token="ops_test-token\n"):
        folder = os.path.join(self.tmp, "bin")
        os.mkdir(folder)
        self.op_log = os.path.join(self.tmp, "op.log")
        self.write("bin/op", FAKE_OP % {"log": self.op_log, "password": self.secret}, 0o700)
        for p in (mock.patch.dict(os.environ, PATH=folder + ":" + os.environ["PATH"]),
                  mock.patch.object(sources, "token_file", self.write("token", token))):
            p.start()
            self.addCleanup(p.stop)

    def hub(self, source, port, every=5, user="root"):
        hub = Hub(LocalStore(os.path.join(self.tmp, "hosts.json")), every, self.tmp, port=port, ssh_port=1, servers=[("127.0.0.1", user, source)])
        self.addCleanup(hub.close)
        hub.start_sources()
        return hub

    def test_which_sources_are_valid(self):
        for s in ("/run/secrets/r720", "op://Servers/R720/password", "op://My vault/R720/iDRAC/password"):
            self.assertTrue(sources.valid(s), s)
        for s in ("r720", "../r720", "op://Servers", "op://Servers/R720", "https://example.com/a/b", "--help", ""):
            self.assertFalse(sources.valid(s), s)

    def test_file(self):
        self.assertEqual(sources.read(self.secret), "test-pass")
        self.assertEqual(sources.read(self.write("spaces", " a b \r\n")), " a b ")
        with self.assertRaisesRegex(Problem, "No such file"):
            sources.read(os.path.join(self.tmp, "missing"))

    def test_1password(self):
        self.fake_op()
        self.assertEqual(sources.read("op://Servers/R720/password"), "test-pass")
        with self.assertRaisesRegex(Problem, "^Reading from 1Password failed: isn't an item$"):
            sources.read("op://Servers/other/password")
        with open(self.op_log) as f:
            log = f.read()
        self.assertNotIn("ops_", log)  # the token is not on the command line
        folder = log.split("--config ")[1].split()[0]
        self.assertFalse(os.path.exists(folder))

    def test_1password_with_a_bad_token(self):
        self.fake_op(token="nonsense")
        self.write("bin/op", "#!/bin/sh\necho \"[ERROR] 2027/01/01 00:00:00 failed to DecodeSACredentials, invalid character 'H'\" >&2; exit 1\n", 0o700)
        with self.assertRaisesRegex(Problem, "token does not hold a valid"):
            sources.read("op://Servers/R720/password")

    def test_1password_is_missing(self):
        with mock.patch.dict(os.environ, PATH=self.tmp), self.assertRaisesRegex(Problem, "op command"):
            sources.read("op://Servers/R720/password")

    def test_connects_without_a_login_and_keeps_the_secret_to_itself(self):
        self.fake_op()
        port, log = self.bmc()
        store = ServerStore(os.path.join(self.tmp, "data"))
        hub = Hub(store, folder=self.tmp, port=port, ssh_port=1, servers=[("127.0.0.1", "op://Servers/R720/username", "op://Servers/R720/password")])
        login = Login(store)
        c = Client(self, hub, login)
        hub.start_sources()
        self.assertTrue(wait_for(hub.monitors))
        self.assertEqual(self.control(log), [])  # reading only
        code = c("GET", "/api/state")[0]
        self.assertEqual(code, 401)
        store.set_login("correct horse battery")
        login.code = None
        c("POST", "/api/login", {"password": "correct horse battery"}, X_Fan_Key=None)
        c.key = c("GET", "/api/session")[1]["key"]
        state = c("GET", "/api/state?host=0")[1]
        h = state["hosts"][0]
        self.assertEqual((h["source"], h["user_source"], h["user"], h["connected"]), ("1Password", "1Password", "root", True))
        for secret in ("test-pass", "ops_", "op://"):
            self.assertNotIn(secret, json.dumps(state))
        # The page can neither replace nor remove it
        for path, body in (("/api/connect", {"ip": "127.0.0.1", "user": "root", "password": "other"}), ("/api/remove", {"host": 0})):
            self.assertEqual(c("POST", path, body)[0], 409)
        self.assertEqual(c("POST", "/api/auto", {"host": 0})[0], 200)
        self.assertEqual(self.control(log), [AUTO])
        with open(store.path) as f:
            self.assertEqual(json.load(f)["hosts"], [])

    def test_user_name_from_a_file(self):
        port, _ = self.bmc()
        hub = self.hub(self.secret, port, user=self.write("r720_user", "root\n"))
        self.assertTrue(wait_for(hub.monitors))
        h = hub.overview()[0]
        self.assertEqual((h["user"], h["user_source"], h["source"]), ("root", "file", "file"))

    def test_without_a_user_name_nothing_signs_in(self):
        port, _ = self.bmc()
        self.sign_ins.clear()
        for text in ("\n", "a\nb\n"):
            hub = self.hub(self.secret, port, user=self.write("r720_user", text))
            self.assertTrue(wait_for(lambda: "empty or not valid" in str(hub.overview()[0]["error"])))
            hub.close()
        self.assertEqual(self.sign_ins, [])

    def test_user_name_changed_while_running(self):
        port, _ = self.bmc()
        name = self.write("r720_user", "root")
        hub = self.hub(self.secret, port, user=name)
        self.assertTrue(wait_for(hub.monitors))
        m = hub.monitors()[0]
        self.restart_bmc(m, port, "test-pass", "--user", "fans")
        self.write("r720_user", "fans")  # the old name gets no answer, which looks like a server that is off
        self.assertTrue(wait_for(lambda: m.ipmi.user == "fans" and not m.error, 90))
        self.assertIs(hub.monitors()[0], m)

    def test_a_refused_password_is_tried_once(self):
        port, _ = self.bmc()
        self.write("r720", "wrong")
        self.sign_ins.clear()
        hub = self.hub(self.secret, port)
        time.sleep(4)  # the source is read several times in this time
        self.assertEqual(self.sign_ins, ["wrong"])
        self.assertIn("refused", str(hub.overview()[0]["error"]))
        hub.refresh(0)  # a button allows one more try
        self.assertTrue(wait_for(lambda: len(self.sign_ins) == 2))
        time.sleep(2)
        self.assertEqual(self.sign_ins, ["wrong"] * 2)
        self.write("r720", "test-pass")
        self.assertTrue(wait_for(hub.monitors))

    def test_no_answer_is_tried_again(self):
        port, _ = self.bmc()
        os.rename(self.secret, self.secret + ".away")
        self.sign_ins.clear()
        hub = self.hub(self.secret, port)
        self.assertTrue(wait_for(lambda: "No such file" in str(hub.overview()[0]["error"])))
        self.assertEqual(self.sign_ins, [])
        answers = [IpmiError("no answer"), IpmiError("no answer")]
        with mock.patch.object(Ipmi, "mc_info", side_effect=answers) as check:
            os.rename(self.secret + ".away", self.secret)
            self.assertTrue(wait_for(lambda: check.call_count == 2))
        self.assertTrue(wait_for(hub.monitors))

    def test_password_changed_while_running(self):
        port, _ = self.bmc()
        hub = self.hub(self.secret, port)
        self.assertTrue(wait_for(lambda: hub.monitors() and hub.monitors()[0].last_ok))
        m = hub.monitors()[0]
        m.set_auto()
        self.restart_bmc(m, port, "new-pass")
        self.sign_ins.clear()
        self.assertTrue(wait_for(lambda: m.rejected, 90))
        time.sleep(3)
        self.assertLessEqual(self.sign_ins.count("test-pass"), 3)  # one failed reading and one check, or a slow third
        seen = len(self.sign_ins)
        time.sleep(7)  # longer than the interval between readings
        self.assertEqual(len(self.sign_ins), seen)
        self.write("r720", "new-pass")
        self.assertTrue(wait_for(lambda: not m.rejected and not m.error, 30))
        self.assertIs(hub.monitors()[0], m)  # the readings and the proof that automatic works are kept
        self.assertTrue(m.auto_proven)

    def test_typed_password_can_be_replaced_after_a_refusal(self):
        port, _ = self.bmc()
        hub = Hub(LocalStore(os.path.join(self.tmp, "hosts.json")), 5, self.tmp, port=port, ssh_port=1)
        self.addCleanup(hub.close)
        host = hub.connect("127.0.0.1", "root", "test-pass")
        m = hub.monitor(host)
        self.assertTrue(wait_for(lambda: m.last_ok))
        self.restart_bmc(m, port, "new-pass")
        self.assertTrue(wait_for(lambda: m.rejected, 90))
        with self.assertRaises(Rejected):
            hub.connect("127.0.0.1", "root", "wrong")
        self.assertTrue(hub.overview()[0]["connected"])
        self.assertEqual(hub.connect("127.0.0.1", "root", "new-pass"), host)
        self.assertTrue(wait_for(lambda: not m.rejected and not m.error, 30))

    def restart_bmc(self, m, port, password, *flags):
        """Restart it with another sign-in right after a reading, so that no command is cut off halfway."""
        self.assertTrue(wait_for(lambda: m.thresholds))
        last = m.last_ok
        self.assertTrue(wait_for(lambda: m.last_ok != last))
        self.simulators[-1].kill()
        self.simulators[-1].wait()
        self.run_simulator("fakebmc.py", "--port", port, "--log", os.path.join(self.tmp, "again"), "--password", password, *flags)

    def test_command_line(self):
        for bad in (["10.0.0.1", "op://Servers/R720", "/a"], ["10.0.0.1", "root", "r720"], ["fans.example", "root", "/a"]):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                cli.main(["--server"] + bad)
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            cli.main(["--server", "10.0.0.1", "a", "/a", "--server", "10.0.0.1", "b", "/b"])


if __name__ == "__main__":
    unittest.main()
