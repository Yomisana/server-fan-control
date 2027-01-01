# SPDX-License-Identifier: Apache-2.0
"""Runs ipmitool and parses its output.

The password reaches ipmitool through an environment variable, never on the command line or in a file.
"""
import os
import re
import shutil
import subprocess

from .i18n import Problem, T

PLACES = ("/opt/homebrew/bin/ipmitool", "/usr/local/bin/ipmitool", "/usr/bin/ipmitool", "/usr/sbin/ipmitool")


class IpmiError(Problem):
    pass


class Rejected(IpmiError):
    """The BMC said that the user name or password is wrong, so the same ones must not be tried again and again."""


def find_ipmitool():
    for p in (shutil.which("ipmitool"),) + PLACES:
        if p and os.access(p, os.X_OK):
            return p
    raise IpmiError(T("找不到 ipmitool。macOS 請執行 brew install ipmitool，Debian 或 Ubuntu 請執行 sudo apt install ipmitool。",
                      "ipmitool was not found. Install it with brew install ipmitool on macOS, or sudo apt install ipmitool on Debian and Ubuntu."))


class Ipmi:
    def __init__(self, ip, user, password, port=623, tool=None, ssh_port=22):
        self.ip, self.user, self._password, self.port, self.ssh_port = ip, user, password, port, ssh_port
        self.tool = tool or find_ipmitool()

    def run(self, *args, timeout=60):
        cmd = [self.tool, "-I", "lanplus", "-H", self.ip, "-p", str(self.port), "-U", self.user, "-E"] + list(args)
        env = dict(os.environ, IPMI_PASSWORD=self._password, IPMITOOL_PASSWORD=self._password, LC_ALL="C")
        try:
            # Its own session, so that Ctrl-C in a terminal does not kill a command halfway
            r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               timeout=timeout, start_new_session=True)
        except subprocess.TimeoutExpired:
            raise IpmiError(T("等了 %d 秒沒有回應", "no answer after %d seconds", timeout))
        out, err = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace").strip()
        if "OEM info dictionary" in err:
            raise IpmiError(T("ipmitool 1.8.19 的安裝有已知問題，請執行 brew update，再執行 brew reinstall ipmitool。",
                              "This ipmitool 1.8.19 has a known packaging problem. Run brew update, then brew reinstall ipmitool."))
        return r.returncode, out, err

    def raw(self, *data):
        """Send a raw command. Raises IpmiError when the BMC does not accept it."""
        code, _, err = self.run("raw", *["0x%02x" % b for b in data], timeout=30)
        if code != 0:
            raise IpmiError(err or "ipmitool exit code %d" % code)

    def mc_info(self):
        """One sign-in. Returns the text of `mc info`, raises Rejected when the password is wrong, or else IpmiError."""
        _, info, err = self.run("-v", "mc", "info")  # only -v tells a wrong password from a BMC that does not answer
        if field(info, "Manufacturer ID"):
            return info
        if re.search(r"RAKP \d (HMAC is|message has) invalid|unauthorized name|invalid integrity check value", err):
            raise Rejected(T("伺服器不接受這組帳號和密碼。為了避免帳號被鎖，工具不會自動重試。",
                             "The server refused this user name and password. They are not tried again automatically, so that the account is not locked."))
        raise IpmiError(T("連不上：%s。請確認 IP、帳號和密碼，還有管理介面的 IPMI Over LAN 是開啟的。",
                          "Could not connect: %s. Check the IP address, user name and password, and that IPMI over LAN is on.",
                          err.splitlines()[-1] if err else T("沒有回應", "no answer")))


def field(text, *names):
    for n in names:
        m = re.search(r"^\s*%s\s*:\s*(\S.*?)\s*$" % re.escape(n), text, re.M)
        if m:
            return m.group(1)
    return ""


def identify(ipmi):
    """Return dict(vendor_id, model, firmware), or raise IpmiError."""
    info = ipmi.mc_info()
    vid = re.match(r"\d+", field(info, "Manufacturer ID"))
    try:
        fru = ipmi.run("fru", "print", "0")[1]
    except IpmiError:
        fru = ""
    return {"vendor_id": int(vid.group()) if vid else None, "model": field(fru, "Product Name", "Board Product"),
            "firmware": field(info, "Firmware Revision")}


UNITS = {"degrees C": "°C", "Volts": "V", "Amps": "A", "Watts": "W"}


def parse_sdr(text):
    """Parse `ipmitool sdr elist full`, keeping sensors that have a number."""
    rows, seen = [], {}
    for line in text.splitlines():
        c = [x.strip() for x in line.split("|")]
        m = re.match(r"(-?\d+(?:\.\d+)?) (\S.*)$", c[4]) if len(c) == 5 else None
        if not m:
            continue
        n = seen[c[0]] = seen.get(c[0], 0) + 1
        unit = UNITS.get(m.group(2), m.group(2))
        name = re.sub(r" RPM$", "", c[0])
        if c[0] == "Temp" and c[3].startswith("3."):  # Dell calls every CPU sensor "Temp"; the entity number tells them apart
            name = "CPU" + c[3][2:]
        rows.append({"id": c[1], "name": name, "raw_name": c[0], "nth": n, "status": c[2],
                     "value": float(m.group(1)), "unit": unit,
                     "kind": {"RPM": "fan", "°C": "temp"}.get(unit, "other")})
    names = [r["name"] for r in rows]
    for r in rows:
        if names.count(r["name"]) > 1:
            r["name"] += " (%s)" % r["id"]
    return rows


def parse_thresholds(text):
    """Parse `ipmitool sensor` into {(name, nth): limits}. Its order matches sdr, so repeated names match by position."""
    result, seen = {}, {}
    for line in text.splitlines():
        c = [x.strip() for x in line.split("|")]
        if len(c) < 10 or c[2] == "discrete":
            continue
        n = seen[c[0]] = seen.get(c[0], 0) + 1

        def num(s):
            try:
                return float(s)
            except ValueError:
                return None
        # Columns are LNR LC LNC UNC UC UNR
        result[(c[0], n)] = dict(zip(("fault_min", "warn_min", "warn_max", "fault_max"), map(num, c[5:9])))
    return result
