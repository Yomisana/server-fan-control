# SPDX-License-Identifier: Apache-2.0
"""Identification, fan control and percentages, with the real ipmitool and ssh against simulators."""
import os
import time
import unittest

from helpers import AUTO, HERE, MANUAL, Case
from rackbreeze.i18n import Refused
from rackbreeze.ipmi import Ipmi, IpmiError, find_ipmitool, identify, parse_sdr, parse_thresholds
from rackbreeze.monitor import Monitor
from rackbreeze.racadm import Racadm, parse_fans


class Identify(Case):
    def check(self, profile, vendor, allowed):
        m = self.module(profile)
        self.assertEqual((str(m.vendor), m.can_control), (vendor, allowed), str(m.reason))
        if not allowed:
            self.assertRaises(Refused, m.set_auto)
            self.assertRaises(Refused, m.set_fixed, 50)
            self.assertEqual(self.control(), [])  # a read-only machine must never get a control command
            rows = parse_sdr(m.ipmi.run("sdr", "elist", "full")[1])
            self.assertEqual(sum(r["kind"] == "fan" for r in rows), 6)


for _p, _v, _a in (("r720", "Dell", True), ("r740-330", "Dell", True), ("r740-334", "Dell", False), ("r740-new", "Dell", False),
                   ("r770-idrac10", "Dell", False), ("dell-nofru", "Dell", False), ("m620", "Dell", False),
                   ("supermicro", "Supermicro", False), ("hpe", "HP", False), ("unknown", "Unknown vendor", False),
                   ("fake-dell-fru", "Unknown vendor", False)):
    setattr(Identify, "test_" + _p.replace("-", "_"), lambda s, a=(_p, _v, _a): s.check(*a))


class Control(Case):
    def fans(self, m):
        return [r["value"] for r in parse_sdr(m.ipmi.run("sdr", "elist", "full")[1]) if r["kind"] == "fan"]

    def test_readings_and_limits(self):
        m = self.module()
        rows = parse_sdr(m.ipmi.run("sdr", "elist", "full")[1])
        self.assertEqual([r["name"] for r in rows if r["kind"] == "temp"], ["Inlet Temp", "Exhaust Temp", "CPU1", "CPU2"])
        t = parse_thresholds(m.ipmi.run("sensor")[1])
        self.assertEqual(t[("Temp", 2)], {"fault_min": 3, "warn_min": 8, "warn_max": 83, "fault_max": 88})

    def test_fixed_only_after_automatic(self):
        m = self.module()
        mon = Monitor(m.ipmi, m, folder=self.tmp)
        self.assertRaises(Refused, mon.set_fixed, 50)
        self.assertEqual(self.control(), [])
        self.assertFalse(mon.left_fixed())
        mon.set_auto()
        for bad in (-1, 101, 5.5, "50", None, True):
            self.assertRaises(ValueError, mon.set_fixed, bad)
        self.assertEqual(self.control(), [AUTO])
        mon.set_fixed(60)
        self.assertTrue(mon.left_fixed())
        self.assertEqual(self.control(), [AUTO, MANUAL, "30 30 02 ff 3c"])
        self.fans(m)
        time.sleep(4)
        high = min(self.fans(m))
        self.assertGreater(high, 9000)
        mon.set_auto()
        time.sleep(4)
        self.assertLess(max(self.fans(m)), high - 2000)
        self.assertFalse(mon.left_fixed())

    def test_failed_speed_goes_back_to_automatic(self):
        m = self.module("r720", "--fail-set")
        mon = Monitor(m.ipmi, m, folder=self.tmp)
        mon.set_auto()
        self.assertRaisesRegex(IpmiError, "back on automatic", mon.set_fixed, 40)
        self.assertEqual(self.control(), [AUTO, MANUAL, "30 30 02 ff 28", AUTO])
        self.assertRaises(Refused, mon.set_fixed, 40)

    def test_refused_automatic_keeps_the_lock(self):
        m = self.module("r720", "--stuck-auto")
        mon = Monitor(m.ipmi, m, folder=self.tmp)
        self.assertRaises(IpmiError, mon.set_auto)
        self.assertRaises(Refused, mon.set_fixed, 40)
        self.assertNotIn(MANUAL, self.control())

    def test_password_is_never_an_argument(self):
        m = self.module()
        seen, tool = os.path.join(self.tmp, "arguments"), os.path.join(self.tmp, "ipmitool")
        with open(tool, "w") as f:
            f.write('#!/bin/sh\necho "$@" >> %s\nexec %s "$@"\n' % (seen, find_ipmitool()))
        os.chmod(tool, 0o755)
        m.ipmi.tool = tool
        mon = Monitor(m.ipmi, m, folder=self.tmp)
        mon.poll()
        mon.set_auto()
        mon.set_fixed(30)
        with open(seen) as f:
            text = f.read()
        self.assertIn("raw", text)
        self.assertNotIn("test-pass", text)

    def test_wrong_password(self):
        m = self.module()
        self.assertRaises(IpmiError, identify, Ipmi("127.0.0.1", "root", "nope", m.ipmi.port))

    def test_old_daily_logs_are_deleted(self):
        m = self.module()
        for name in ("127.0.0.1-20200101.csv", "10.0.0.1-20200101.csv", "127.0.0.1-notes.csv"):
            open(os.path.join(self.tmp, name), "w").close()
        mon = Monitor(m.ipmi, m, folder=self.tmp, keep_days=30)
        mon.path = os.path.join(self.tmp, "127.0.0.1-20200102.csv")  # as if it had been running since then
        mon.poll()
        left = os.listdir(self.tmp)
        self.assertNotIn("127.0.0.1-20200101.csv", left)
        self.assertIn("10.0.0.1-20200101.csv", left)
        self.assertIn("127.0.0.1-notes.csv", left)
        self.assertIn(time.strftime("127.0.0.1-%Y%m%d.csv"), left)


class Percent(Case):
    def reader(self, password, *flags):
        r = Racadm("127.0.0.1", "root", password, self.ssh(*flags))
        self.addCleanup(r.close)
        return r

    def test_parse(self):
        with open(os.path.join(HERE, "getsensorinfo.txt")) as f:
            text = f.read()
        self.assertEqual(parse_fans(text), {"Fan%d" % i: 33 for i in range(1, 7)})
        self.assertNotIn("Fan3", parse_fans(text.replace("5160RPM     600RPM      NA          33%", "5160RPM     600RPM      NA          144%")))
        self.assertEqual(parse_fans("ERROR"), {})

    def test_one_login_is_shared(self):
        r = self.reader("test-pass")
        for _ in range(3):
            self.assertEqual(len(r.fans()), 6)
        self.assertTrue(r.shared)
        self.assertEqual(self.lines(self.ssh_log, "login"), ["login ok"])
        self.assertEqual(set(self.lines(self.ssh_log, "exec")), {"exec racadm getsensorinfo"})
        folder = r.dir
        with open(os.path.join(folder, "askpass")) as f:
            self.assertNotIn("test-pass", f.read())
        r.close()
        self.assertFalse(os.path.exists(folder))

    def test_helper_of_an_older_version_is_replaced(self):
        old = os.path.join(self.tmp, "askpass")
        with open(old, "w") as f:
            f.write('#!/bin/sh\nprintf "%s\\n" "$FANCTL_SSH_PASSWORD"\n')
        os.chmod(old, 0o700)
        r = self.reader("test-pass")
        r.helper_folder = self.tmp
        self.assertEqual(len(r.fans()), 6)

    def test_works_when_sharing_is_refused(self):
        r = self.reader("test-pass", "--one-channel")
        for _ in range(3):
            self.assertEqual(len(r.fans()), 6)
        self.assertFalse(r.shared)

    def test_wrong_password_is_tried_once(self):
        m = self.module()
        m.percent_reader = self.reader("nope")
        mon = Monitor(m.ipmi, m, folder=self.tmp)
        mon.loop_percent()  # ends by itself after a refusal
        self.assertEqual(self.lines(self.ssh_log, "login"), ["login bad"])
        self.assertIn("not tried again", str(mon.state()["percent_error"]))

    def test_percent_follows_control(self):
        m = self.module()
        m.percent_reader = self.reader("test-pass", "--bmc-log", self.log)
        mon = Monitor(m.ipmi, m, folder=self.tmp)
        mon.poll()

        def now():
            mon.poll_percent()
            return {r["percent"] for r in mon.state()["rows"] if r["kind"] == "fan"}
        self.assertEqual(now(), {33})
        mon.set_auto()
        self.assertEqual(now(), {20})
        mon.set_fixed(45)
        self.assertEqual(now(), {45})


if __name__ == "__main__":
    unittest.main()
