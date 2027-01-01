# SPDX-License-Identifier: Apache-2.0
"""The list of servers."""
import ipaddress
import threading
import time

from . import sources
from .i18n import Problem, Refused, T, message_of
from .ipmi import Ipmi, Rejected, identify
from .monitor import Monitor
from .vendors import pick

FIRST, LONGEST = 30, 900  # seconds between tries to read a source and connect. The wait doubles each time
SILENT = 300  # seconds without an answer after which a source is read again, in case the user name was changed


def check_user(user):
    user = user.strip() if isinstance(user, str) else ""
    if not user or len(user) > 64 or not user.isprintable():
        raise Refused(T("請輸入帳號。", "Enter the user name."))
    return user


def check_password(password):
    if not isinstance(password, str) or not password or len(password) > 200 or any(ord(c) < 32 for c in password):
        raise Refused(T("請輸入密碼。", "Enter the password."))


class Hub:
    def __init__(self, store, every=10, folder=None, keep_days=None, port=623, ssh_port=22, servers=()):
        """servers is a list of (ip, user, source) whose password is read from that source. The user can be a source too. See sources.py."""
        self.store, self.port, self.ssh_port = store, port, ssh_port
        self.options = {"every": max(5, every), "folder": folder, "keep_days": keep_days}
        self.lock = threading.Lock()
        self.entries, self.next_id = {}, 0
        self.stop_note = ""  # shown next to the speed control
        self.closed = threading.Event()
        for s in servers:
            self._entry(*s)
        for h in store.hosts():
            if h["ip"] not in [s[0] for s in servers]:
                self._entry(h["ip"], h["user"], saved=h["saved"])

    def _entry(self, ip, user, source=None, saved=False):
        from_source = bool(source) and sources.is_source(user)
        e = {"id": self.next_id, "ip": ip, "user": "" if from_source else user, "user_source": user if from_source else None, "saved": saved, "source": source, "monitor": None, "error": "",
             "busy": False, "wake": threading.Event()}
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
        user = check_user(user)
        check_password(password)
        with self.lock:
            e = next((x for x in self.entries.values() if x["ip"] == ip), None)
            if e and e["source"]:
                raise Refused(T("這台的登入資料由服務的設定提供，不用輸入。", "The sign-in of this server comes from the settings of the service."))
            if e and (e["busy"] or (e["monitor"] and not e["monitor"].rejected)):
                raise Refused(T("這台已經在清單裡了。", "That server is already in the list."))
            new = e is None
            e = e or self._entry(ip, user)
            e["busy"], e["error"] = True, ""
        try:
            m = self._sign_in(e, user, password)
            e["saved"] = bool(remember and self.store.can_remember)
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

    def _sign_in(self, e, user, password):
        """One sign-in with this password. A server that was being read goes on with it."""
        ipmi, m = Ipmi(e["ip"], user, password, self.port, ssh_port=self.ssh_port), e["monitor"]
        if m:
            ipmi.mc_info()
            m.new_password(user, password)
        else:
            m = Monitor(ipmi, pick(ipmi, identify(ipmi)), **self.options)
            m.start()
        with self.lock:
            e["monitor"], e["user"], e["error"] = m, user, ""
        return m

    def start_sources(self):
        """Keep the servers with a source connected, in the background and without a login."""
        for e in self.entries.values():
            if e["source"]:
                threading.Thread(target=self._keep, args=(e,), daemon=True).start()

    def _keep(self, e):
        """Each user name and password that a server refused is tried once. After that the source has to give something different."""
        used, wait, signed = None, FIRST, 0
        while not self.closed.is_set():
            m = e["monitor"]
            if m and not m.rejected and (not m.error or time.time() - (m.last_ok or signed) < SILENT):
                wait = FIRST
                self.closed.wait(2)
                continue
            e["busy"] = True
            try:
                pair = sources.sign_in(e["user_source"] or e["user"], e["source"])
                check_user(pair[0])
                check_password(pair[1])
                if pair != used:
                    self._sign_in(e, *pair)
                    used, signed = pair, time.time()
                    continue
                e["error"] = T("伺服器不接受 %s 裡的帳號和密碼。來源更新後會自動再連，最慢 15 分鐘。",
                               "The server refused the user name and password from %s. It connects again once the source has new ones, within 15 minutes.", sources.kind(e["source"]))
            except Rejected as error:
                used, e["error"] = pair, error.message
            except Exception as error:  # no password or no answer, so nothing was refused
                e["error"] = (T("%s 裡的帳號或密碼是空的，或格式不對。", "The user name or password from %s is empty or not valid.", sources.kind(e["source"]))
                              if isinstance(error, Refused) else message_of(error))
            finally:
                e["busy"] = False
            if e["wake"].wait(wait):  # somebody pressed a button, which allows one more try
                e["wake"].clear()
                used, wait = None, FIRST
            else:
                wait = min(wait * 2, LONGEST)

    def refresh(self, host):
        e = self.entries.get(host) if isinstance(host, int) and not isinstance(host, bool) else None
        if e and e["source"] and (not e["monitor"] or e["monitor"].rejected):
            e["wake"].set()
        else:
            self.monitor(host).refresh()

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
        if e["source"]:
            raise Refused(T("這台寫在服務的設定裡，請從那裡移除。", "This server is in the settings of the service. Remove it there."))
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
            if m and m.rejected and e["error"]:
                d["error"] = e["error"]
            out.append(dict(d, id=e["id"], connected=bool(m), busy=e["busy"], saved=e["saved"],
                            source=e["source"] and sources.kind(e["source"]),
                            user_source=e["user_source"] and sources.kind(e["user_source"])))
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
        self.closed.set()
        for e in self.entries.values():
            e["wake"].set()
        for m in self.monitors():
            m.close()
