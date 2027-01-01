# SPDX-License-Identifier: Apache-2.0
"""Starts the simulators. No test connects to a real server."""
import json
import http.client
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from rackbreeze import racadm  # noqa: E402
from rackbreeze.ipmi import Ipmi, IpmiError, identify  # noqa: E402
from rackbreeze.vendors import pick  # noqa: E402
from rackbreeze.web import make_server  # noqa: E402

os.environ["RACKBREEZE_LANG"] = "en"
racadm.OPTIONS = racadm.OPTIONS + ["-o", "LogLevel=ERROR"]
racadm.Racadm.known_hosts = "/dev/null"  # the simulated host key is new every time
SIMULATORS = os.environ.get("SIMULATOR_PYTHON", sys.executable)  # a Python that has pyghmi and paramiko
AUTO, MANUAL = "30 30 01 01", "30 30 01 00"


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Case(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = d.name
        self.simulators = []

    def run_simulator(self, name, *args):
        p = subprocess.Popen([SIMULATORS, os.path.join(HERE, name)] + [str(a) for a in args],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.simulators.append(p)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def bmc(self, profile="r720", *flags):
        """Start a simulated BMC. Returns (port, log file)."""
        for _ in range(3):  # another test run can take the free port first
            port, log = free_port(socket.SOCK_DGRAM), os.path.join(self.tmp, "raw-%s-%s.log" % (profile, time.time()))
            p = self.run_simulator("fakebmc.py", "--profile", profile, "--port", port, "--log", log, *flags)
            for _ in range(40):
                time.sleep(.25)
                if p.poll() is not None:
                    break
                try:
                    identify(Ipmi("127.0.0.1", "root", "test-pass", port))
                except IpmiError:
                    continue
                if os.path.exists(log):  # this simulator answered, and not the one of another test run
                    return port, log
        self.fail("the simulated BMC does not answer")

    def module(self, profile="r720", *flags):
        port, self.log = self.bmc(profile, *flags)
        ipmi = Ipmi("127.0.0.1", "root", "test-pass", port)
        return pick(ipmi, identify(ipmi))

    def ssh(self, *flags):
        port, self.ssh_log = free_port(), os.path.join(self.tmp, "ssh-%s.log" % time.time())
        self.run_simulator("fakessh.py", "--port", port, "--log", self.ssh_log, *flags)
        for _ in range(40):
            time.sleep(.25)
            try:
                socket.create_connection(("127.0.0.1", port), 1).close()
                return port
            except OSError:
                pass
        self.fail("the simulated ssh server did not start")

    @staticmethod
    def lines(path, start):
        with open(path) as f:
            return [x.strip() for x in f if x.startswith(start)]

    def control(self, log=None):
        """The control commands that the BMC received, in order."""
        return self.lines(log or self.log, "30 ")


class Client:
    """A small browser: keeps the cookie, sends the key."""

    def __init__(self, case, hub, login=None):
        server, self.key = make_server(hub, login)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        case.addCleanup(server.server_close)
        case.addCleanup(server.shutdown)
        case.addCleanup(hub.close)
        self.port, self.cookie, self.server = server.server_address[1], None, server

    def __call__(self, method, path, body=None, **headers):
        """Send one request. A header set to None is left out."""
        h = {"X-Fan-Key": self.key, "Cookie": self.cookie}
        if method == "POST":
            h.update({"Content-Type": "application/json", "Origin": "http://127.0.0.1:%d" % self.port})
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        c.request(method, path, body if isinstance(body, (str, type(None))) else json.dumps(body), {k: v for k, v in h.items() if v is not None})
        r = c.getresponse()
        text = r.read().decode()
        if r.getheader("Set-Cookie"):
            self.set_cookie = r.getheader("Set-Cookie")
            self.cookie = self.set_cookie.split(";")[0]
        return r.status, json.loads(text) if "json" in r.getheader("Content-Type") else text
