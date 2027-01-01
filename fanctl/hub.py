# SPDX-License-Identifier: Apache-2.0
"""The list of servers."""
import ipaddress
import threading

from .i18n import Problem, Refused, T, message_of
from .ipmi import Ipmi, identify
from .monitor import Monitor
from .vendors import pick


class Hub:
    def __init__(self, store, every=10, folder=None, keep_days=None, port=623, ssh_port=22):
        self.store, self.port, self.ssh_port = store, port, ssh_port
        self.options = {"every": max(5, every), "folder": folder, "keep_days": keep_days}
        self.lock = threading.Lock()
        self.entries, self.next_id = {}, 0
        self.stop_note = ""  # shown next to the speed control
        for h in store.hosts():
            self._entry(h["ip"], h["user"], h["saved"])

    def _entry(self, ip, user, saved=False):
        e = {"id": self.next_id, "ip": ip, "user": user, "saved": saved, "monitor": None, "error": "", "busy": False}
        self.entries[self.next_id] = e
        self.next_id += 1
        return e

    def monitors(self):
        with self.lock:
            return [e["monitor"] for e in self.entries.values() if e["monitor"]]

    def monitor(self, host):
        e = self.entries.get(host) if isinstance(host, int) and not isinstance(host, bool) else None
        if not e or not e["monitor"]:
            raise Refused(T("沒有這台主機，或還沒有連上。", "There is no such server, or it is not connected."))
        return e["monitor"]

    def connect(self, ip, user, password, remember=False):
        """Sign in to a server and start reading it. Returns its id."""
        try:
            ip = str(ipaddress.ip_address(str(ip).strip()))
        except ValueError:
            raise Refused(T("這不是 IP 位址。", "That is not an IP address."))
        user = user.strip() if isinstance(user, str) else ""
        if not user or len(user) > 64 or not user.isprintable():
            raise Refused(T("請輸入帳號。", "Enter the user name."))
        if not isinstance(password, str) or not password or len(password) > 200 or any(ord(c) < 32 for c in password):
            raise Refused(T("請輸入密碼。", "Enter the password."))
        with self.lock:
            e = next((x for x in self.entries.values() if x["ip"] == ip), None)
            if e and (e["monitor"] or e["busy"]):
                raise Refused(T("這台已經在清單裡了。", "That server is already in the list."))
            new = e is None
            e = e or self._entry(ip, user)
            e["busy"], e["error"] = True, ""
        try:
            ipmi = Ipmi(ip, user, password, self.port, ssh_port=self.ssh_port)
            m = Monitor(ipmi, pick(ipmi, identify(ipmi)), **self.options)
            m.start()
            with self.lock:
                e["monitor"], e["user"], e["saved"] = m, user, bool(remember and self.store.can_remember)
            try:
                self.store.put(ip, user, password if remember else None)
            except OSError as error:
                e["saved"] = False
                m.message = T("主機清單存不起來：%s", "The server list can't be saved: %s", str(error))
            return e["id"]
        except Exception as error:
            with self.lock:
                e["error"] = message_of(error) if isinstance(error, Problem) else "internal error"
                if new and not e["monitor"]:
                    del self.entries[e["id"]]
            raise
        finally:
            e["busy"] = False

    def connect_saved(self):
        """Connect the servers whose password was saved, in the background. Called after a login."""
        def one(ip, user, password):
            try:
                self.connect(ip, user, password, True)
            except Problem:
                pass  # shown in the list
        for e in list(self.entries.values()):
            password = self.store.password(e["ip"]) if e["saved"] and not e["monitor"] and not e["busy"] else None
            if password:
                threading.Thread(target=one, args=(e["ip"], e["user"], password), daemon=True).start()

    def remove(self, host):
        e = self.entries.get(host) if isinstance(host, int) and not isinstance(host, bool) else None
        if not e or e["busy"]:
            raise Refused(T("沒有這台主機。", "There is no such server."))
        if e["monitor"] and e["monitor"].left_fixed():
            raise Refused(T("這台的風扇還是固定轉速。請先按「恢復自動」，再從清單移除。",
                            "The fans of this server are still fixed. Press Automatic first, then remove it."))
        with self.lock:
            self.entries.pop(host, None)
        if e["monitor"]:
            e["monitor"].close()
        self.store.delete(e["ip"])

    def overview(self):
        out = []
        with self.lock:
            entries = list(self.entries.values())
        for e in entries:
            m = e["monitor"]
            d = m.state() if m else {"ip": e["ip"], "user": e["user"], "error": e["error"], "rows": []}
            out.append(dict(d, id=e["id"], connected=bool(m), busy=e["busy"], saved=e["saved"]))
        return out

    def restore_all(self):
        """Put every server that this run left on a fixed speed back on automatic. Returns [(ip, error or None)]."""
        done = []

        def one(m):
            try:
                m.set_auto()
                done.append((m.ipmi.ip, None))
            except Problem as error:
                done.append((m.ipmi.ip, error))
        threads = [threading.Thread(target=one, args=(m,)) for m in self.monitors() if m.left_fixed()]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        return done

    def close(self):
        for m in self.monitors():
            m.close()
