# SPDX-License-Identifier: Apache-2.0
"""Reads each fan's PWM percentage from an iDRAC with `racadm getsensorinfo` over ssh. That read-only command is the only one it runs.

The password reaches ssh through an askpass helper that reads an environment variable. One ssh connection is shared
where the iDRAC allows it, so that its login log does not keep growing.
"""
import os
import re
import shutil
import subprocess
import tempfile

from .i18n import Problem, T

COMMAND = "racadm getsensorinfo"
ASKPASS = '#!/bin/sh\nprintf "%s\\n" "$RACKBREEZE_SSH_PASSWORD"\n'  # gives ssh the password without writing it anywhere
OPTIONS = ["-F", "/dev/null", "-T", "-o", "StrictHostKeyChecking=accept-new", "-o", "ConnectTimeout=15",
           "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive",
           "-o", "NumberOfPasswordPrompts=1", "-o", "ServerAliveInterval=20",
           "-o", "KexAlgorithms=+diffie-hellman-group14-sha1", "-o", "HostKeyAlgorithms=+ssh-rsa",
           "-o", "ControlMaster=auto", "-o", "ControlPersist=150"]


class RacadmError(Problem):
    fatal = False  # True means do not try again, so that the account is not locked


def parse_fans(text):
    """Return {fan name: percent}. Values outside 0 to 100 are dropped."""
    fans, inside = {}, False
    for line in text.splitlines():
        if line.startswith("Sensor Type"):
            inside = line.split(":", 1)[-1].strip().upper() == "FAN"
            continue
        m = re.match(r"\s*(\S.*?)\s{2,}\S+\s+\d+\s*RPM\s.*?(\d+)\s*%\s*$", line) if inside else None
        if m and int(m.group(2)) <= 100:
            fans[re.sub(r"^System Board ", "", m.group(1))] = int(m.group(2))
    return fans


class Racadm:
    known_hosts = None  # a file to use in place of ~/.ssh/known_hosts
    helper_folder = None  # where the askpass helper goes when programs can't run from /tmp, as in many containers

    def __init__(self, ip, user, password, port=22):
        self.ip, self.user, self._password, self.port = ip, user, password, port
        self.dir = None
        self.shared = False  # whether the last read reused a connection that was already signed in

    def _setup(self):
        if self.dir:
            return
        if not shutil.which("ssh"):
            raise RacadmError(T("這台電腦沒有 ssh", "ssh is not installed here"))
        self.dir = tempfile.mkdtemp(prefix="fan", dir="/tmp")  # short on purpose: socket paths have a length limit. Mode 0700
        self.askpass = os.path.join(self.helper_folder or self.dir, "askpass")
        try:
            with open(self.askpass) as f:
                old = f.read()
        except OSError:
            old = None
        if old != ASKPASS:  # missing, or left by another version in a folder that is kept
            tmp = "%s.%d.%d" % (self.askpass, os.getpid(), id(self))
            with open(tmp, "w") as f:
                f.write(ASKPASS)
            os.chmod(tmp, 0o700)
            os.replace(tmp, self.askpass)  # at once, since other connections may be using it
        if not os.access(self.askpass, os.X_OK):
            raise RacadmError(T("%s 裡不能執行程式，所以不能用 ssh", "programs can't run from %s, so ssh can't be used", os.path.dirname(self.askpass)))

    def _ssh(self, extra, timeout):
        folder = self.dir
        if not folder:
            raise RacadmError(T("已經停止", "stopped"))
        env = dict(os.environ, RACKBREEZE_SSH_PASSWORD=self._password, SSH_ASKPASS=self.askpass, SSH_ASKPASS_REQUIRE="force", LC_ALL="C")
        env.setdefault("DISPLAY", ":0")  # older ssh versions need this before they use askpass
        cmd = ["ssh"] + OPTIONS + (["-o", "UserKnownHostsFile=" + self.known_hosts] if self.known_hosts else [])
        cmd += ["-S", os.path.join(folder, "s"), "-p", str(self.port), "-l", self.user] + extra
        # The shared connection stays in the background and holds stderr open, so stderr goes to a file and not a pipe
        with tempfile.TemporaryFile() as err:
            r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                               timeout=timeout, start_new_session=True)
            err.seek(0)
            return r.returncode, r.stdout.decode("utf-8", "replace"), err.read().decode("utf-8", "replace").strip()

    def fans(self):
        self._setup()
        try:
            alive = self._ssh(["-O", "check", "--", self.ip], 10)[0] == 0
            _, out, err = self._ssh(["--", self.ip, COMMAND], 60)
        except subprocess.TimeoutExpired:
            self.shared = False
            raise RacadmError(T("ssh 等太久沒有回應", "ssh took too long to answer"))
        self.shared = alive and "mux" not in err and "ControlSocket" not in err
        fans = parse_fans(out)
        if fans:
            return fans
        e = RacadmError(err.splitlines()[-1] if err else T("iDRAC 沒有回報 PWM 百分比", "the iDRAC reported no PWM percentage"))
        if "Permission denied" in err:
            e = RacadmError(T("ssh 登入被拒絕，不會再重試", "the ssh sign-in was refused, so it is not tried again"))
            e.fatal = True
        elif "HOST KEY VERIFICATION FAILED" in err.upper():
            e = RacadmError(T("這台的 ssh 金鑰和上次不同，請先確認原因", "the ssh host key changed since last time. Find out why first"))
            e.fatal = True
        raise e

    def close(self):
        if not self.dir:
            return
        folder, self.dir = self.dir, None
        try:
            subprocess.run(["ssh", "-F", "/dev/null", "-S", os.path.join(folder, "s"), "-O", "exit", "--", self.ip],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
        shutil.rmtree(folder, ignore_errors=True)
