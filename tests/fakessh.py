#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""A simulated iDRAC ssh server that knows `racadm getsensorinfo` only. Needs paramiko.

--bmc-log makes the percentages follow a fakebmc.py. --one-channel refuses a second command on one connection."""
import argparse, os, re, socket, threading, time
import paramiko
a = argparse.ArgumentParser()
a.add_argument("--port", type=int, required=True); a.add_argument("--log", required=True)
a.add_argument("--address", default="127.0.0.1"); a.add_argument("--one-channel", action="store_true"); a.add_argument("--bmc-log")
a = a.parse_args()
KEY = paramiko.ECDSAKey.generate()
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "getsensorinfo.txt")) as f:
    SAMPLE = f.read()
def note(s):
    with open(a.log, "a") as f: f.write(s + "\n")
def text():
    p = "33"
    if a.bmc_log and os.path.exists(a.bmc_log):
        with open(a.bmc_log) as f:
            for x in f:
                m = re.match(r"30 30 02 ff (\w\w)", x)
                p = str(int(m.group(1), 16)) if m else "20" if x.startswith("30 30 01 01") else p
    return re.sub(r"33%", p + "%", SAMPLE)
class S(paramiko.ServerInterface):
    n = 0
    def get_allowed_auths(self, u): return "password"
    def check_auth_password(self, u, p):
        ok = (u, p) == ("root", "test-pass"); note("login " + ("ok" if ok else "bad"))
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED
    def check_channel_request(self, kind, i):
        self.n += 1
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED if a.one_channel and self.n > 1 else paramiko.OPEN_SUCCEEDED
    def check_channel_exec_request(self, ch, cmd):
        note("exec " + cmd.decode())
        def go():
            time.sleep(.2); ok = cmd == b"racadm getsensorinfo"
            ch.sendall(text().replace("\n", "\r\n") if ok else "ERROR"); ch.send_exit_status(0 if ok else 1); ch.close()
        threading.Thread(target=go, daemon=True).start(); return True
def client(c):
    try:
        t = paramiko.Transport(c); t.add_server_key(KEY); t.start_server(server=S())
        while t.is_active(): time.sleep(.5)
    except Exception as e: note("err %s" % type(e).__name__)
s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((a.address, a.port)); s.listen(20)
while True:
    threading.Thread(target=client, args=(s.accept()[0],), daemon=True).start()
