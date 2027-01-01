#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""A simulated BMC for the tests. The real ipmitool connects to it over IPMI 2.0 (lanplus). Needs pyghmi.

Use: fakebmc.py --profile r720 --port 6230 --log /tmp/raw.log"""
import argparse, struct, time, random
from pyghmi.ipmi.bmc import Bmc
PROFILES = {  # vendor id, product id, firmware (major, minor as BCD), FRU vendor, FRU model
    "r720": (674, 256, 2, 0x65, "DELL", "PowerEdge R720"),
    "r740-new": (674, 256, 4, 0x22, "DELL", "PowerEdge R740"),
    "r740-330": (674, 256, 3, 0x30, "DELL", "PowerEdge R740"),
    "r740-334": (674, 256, 3, 0x34, "DELL", "PowerEdge R740"),
    "r770-idrac10": (674, 256, 1, 0x20, "DELL", "PowerEdge R770"),
    "dell-nofru": (674, 256, 2, 0x65, None, None),
    "m620": (674, 256, 2, 0x65, "DELL", "PowerEdge M620"),
    "supermicro": (10876, 2404, 3, 0x88, "Supermicro", "X10DRi"),
    "hpe": (11, 8192, 2, 0x70, "HP", "ProLiant DL380 Gen9"),
    "unknown": (54321, 1, 1, 0x02, "ACME", "Server 9000"),
    "fake-dell-fru": (54321, 1, 2, 0x65, "DELL", "PowerEdge R720"),
}
T, F, V, A, W = 1, 18, 4, 5, 6  # unit codes
# name, number, entity id, instance, sensor type, unit, M, B, Rexp, limits (LNR LC LNC UNC UC UNR)
def sensors():
    s = [("Fan%d RPM" % i, 0x2F + i, 7, 1, 4, F, 120, 0, 0, (None, 360, 600, None, None, None)) for i in range(1, 7)]
    s += [("Inlet Temp", 0x04, 7, 1, 1, T, 1, -128, 0, (None, -7, 3, 42, 47, None)),
          ("Exhaust Temp", 0x01, 7, 1, 1, T, 1, -128, 0, (None, 3, 8, 70, 75, None)),
          ("Temp", 0x0E, 3, 1, 1, T, 1, -128, 0, (None, 3, 8, 83, 88, None)),
          ("Temp", 0x0F, 3, 2, 1, T, 1, -128, 0, (None, 3, 8, 83, 88, None)),
          ("Current 1", 0x6A, 10, 1, 3, A, 2, 0, -1, (None,) * 6),
          ("Voltage 1", 0x6C, 10, 1, 2, V, 2, 0, 0, (None,) * 6),
          ("Pwr Consumption", 0x77, 7, 1, 3, W, 14, 0, 0, (None, None, None, 896, 980, None))]
    return s
def tc(n, bits):
    return n & ((1 << bits) - 1)
def ck(b):
    return bytes([(-sum(b)) & 0xFF])
def fru(mfg, name):
    def f(x): return bytes([0xC0 | len(x)]) + x.encode()
    p = bytes([1, 0, 25]) + f(mfg) + f(name) + f("") + f("") + f("FAKE0000") + f("") + f("") + b"\xC1"
    p += b"\0" * ((-(len(p) + 1)) % 8)
    p = bytes([1, (len(p) + 1) // 8]) + p[2:]
    p += ck(p)
    h = bytes([1, 0, 0, 0, 1, 0, 0])
    return h + ck(h) + p
class Fake(Bmc):
    def __init__(self, prof, log, fail_set=False, stuck_auto=False, **kw):
        super().__init__(**kw)
        m, p, maj, mi, fm, fn = PROFILES[prof]
        self.mfgid, self.prodid, self.firmwaremajor, self.firmwareminor = m, p, maj, mi
        self.deviceid, self.additionaldevices = 0x20, 0xDF
        self.fru, self.s, self.log = (fru(fm, fn) if fm else None), sensors(), log
        self.fail_set, self.stuck_auto = fail_set, stuck_auto
        self.auto, self.pct, self.cpu, self.t, self.dell, self.maj = True, 20.0, 48.0, time.time(), m == 674, maj
        self.locked = m == 674 and ((maj, mi) >= (3, 0x34) or prof == "r770-idrac10")
        self.target = 20
        self.rec = [self.sdr(i, x) for i, x in enumerate(self.s, 1)]
    def send_device_id(self, s):  # the built-in one has wrong field lengths
        s.send_ipmi_response(data=[self.deviceid, 1, self.firmwaremajor, self.firmwareminor, 2, self.additionaldevices]
                             + list(struct.pack("<I", self.mfgid)[:3]) + list(struct.pack("<H", self.prodid)))
    def sdr(self, i, x):
        name, num, eid, inst, st, unit, M, B, rexp, th = x
        raw = [0 if v is None else self.enc(x, v) for v in th]
        mask = sum(1 << b for b, v in zip((2, 1, 0, 3, 4, 5), th) if v is not None)
        body = bytes([0x20, 0, num, eid, inst, 0x7F, 0x68, st, 1]) + struct.pack("<HHH", 0, 0, mask)
        body += bytes([0, unit, 0, 0, M & 0xFF, (tc(M, 10) >> 8) << 6, B & 0xFF, (tc(B, 10) >> 8) << 6, 0, tc(rexp, 4) << 4])
        lnr, lc, lnc, unc, uc, unr = raw
        body += bytes([0, 0, 0, 0, 255, 0, unr, uc, unc, lnr, lc, lnc, 1, 1, 0, 0, 0, 0xC0 | len(name)]) + name.encode()
        return struct.pack("<HBBB", i, 0x51, 1, len(body)) + body
    @staticmethod
    def enc(x, v):
        return max(0, min(255, round((v / 10 ** x[8] - x[7]) / x[6])))
    def step(self):
        n = time.time(); dt = min(n - self.t, 5); self.t = n
        if self.auto: self.target = 20 + max(0, self.cpu - 50) * 2
        self.pct += (self.target - self.pct) * min(1, dt * .8)
        self.cpu += ((78 - self.pct * .6) - self.cpu) * min(1, dt * .05)
    def value(self, x):
        n = x[0]; j = random.uniform(-.4, .4)
        if x[5] == F: return max(0, 180 * self.pct + (x[1] % 3) * 60)
        return {"Inlet Temp": 23, "Exhaust Temp": self.cpu - 12, "Temp": self.cpu + (x[1] - 14) * 3 + j,
                "Current 1": .8, "Voltage 1": 112, "Pwr Consumption": 182}[n]
    def handle_raw_request(self, r, s):
        nf, c, d = r["netfn"], r["command"], list(bytearray(r["data"]))
        with open(self.log, "a") as f:
            f.write("%02x %02x %s\n" % (nf, c, " ".join("%02x" % b for b in d)))
        self.step()
        ok, err = (lambda data=(): s.send_ipmi_response(data=list(data))), (lambda c: s.send_ipmi_response(code=c))
        if (nf, c) == (0x0A, 0x20): return ok(struct.pack("<BHHII", 0x51, len(self.rec), 0, 1, 1) + b"\x02")
        if (nf, c) == (0x0A, 0x22): return ok([1, 0])
        if (nf, c) == (0x0A, 0x23):
            i = d[2] | d[3] << 8; i = i or 1
            if i > len(self.rec): return err(0xCB)
            return ok(struct.pack("<H", i + 1 if i < len(self.rec) else 0xFFFF) + self.rec[i - 1][d[4]:d[4] + d[5]])
        if nf == 4 and c in (0x2D, 0x27):
            x = next((x for x in self.s if x[1] == d[0]), None)
            if x is None: return err(0xCB)
            if c == 0x2D: return ok([self.enc(x, self.value(x)), 0xC0, 0, 0x80])
            th = x[9]; order = (2, 1, 0, 3, 4, 5)
            return ok([sum(1 << b for b, k in enumerate(order) if th[k] is not None)] + [0 if th[k] is None else self.enc(x, th[k]) for k in order])
        if nf == 0x0A and c in (0x10, 0x11):
            if self.fru is None or d[0]: return err(0xCB)
            if c == 0x10: return ok(struct.pack("<HB", len(self.fru), 0))
            o = d[1] | d[2] << 8; b = self.fru[o:o + d[3]]
            return ok(bytes([len(b)]) + b)
        if (nf, c) == (0x30, 0x30) and self.dell:
            if self.locked: return err(0xD4)
            if d == [1, 1]:
                if self.stuck_auto: return err(0xC0)
                self.auto = True; return ok()
            if d == [1, 0]: self.auto = False; return ok()
            if d[:2] == [2, 0xFF] and len(d) == 3 and d[2] <= 100:
                if self.fail_set: return err(0xC0)
                self.target = d[2] if not self.auto else self.target
                return ok()
            return err(0xCC)
        return super().handle_raw_request(r, s)
if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--profile", choices=PROFILES, default="r720"); a.add_argument("--port", type=int, default=6230)
    a.add_argument("--address", default="127.0.0.1"); a.add_argument("--log", default="/tmp/raw.log"); a.add_argument("--fail-set", action="store_true"); a.add_argument("--stuck-auto", action="store_true"); a.add_argument("--password", default="test-pass"); a.add_argument("--user", default="root")
    a = a.parse_args()
    Fake(a.profile, a.log, a.fail_set, a.stuck_auto, authdata={a.user: a.password}, port=a.port, address=a.address).listen()
