# SPDX-License-Identifier: Apache-2.0
"""Reads one server at an interval, logs to CSV, and decides when its fans may be controlled."""
import csv
import glob
import os
import threading
import time

from .i18n import Refused, T, message_of
from .ipmi import IpmiError, Rejected, parse_sdr, parse_thresholds
from .racadm import RacadmError

SLOW = 60    # seconds between percentage reads when each one needs a new sign-in
KEEP = 8640  # readings kept in memory, about a day at one every 10 seconds


class Monitor:
    def __init__(self, ipmi, module, every=10, folder=None, keep_days=None):
        """With keep_days, one log file is used per day and older ones are deleted. Without it, one file per run."""
        self.ipmi, self.module, self.every, self.keep_days = ipmi, module, every, keep_days
        self.lock = threading.Lock()     # guards the state below
        self.control = threading.Lock()  # one control action at a time
        self.wake, self.wake_percent, self.stop = threading.Event(), threading.Event(), threading.Event()
        self.percents, self.percent_ok, self.percent_error = {}, None, ""
        self.history, self.rows, self.thresholds = [], [], {}
        self.first = 0                   # serial number of history[0]
        self.error, self.last_ok, self.message = "", None, ""
        self.mode, self.percent, self.auto_proven = "unknown", None, False
        self.rejected = False            # the BMC refused the password, so nothing signs in until something changes
        self.percent_thread = None
        self.touched = False             # whether this run sent a control command
        self.folder = folder or os.path.expanduser("~/fan-logs")
        os.makedirs(self.folder, exist_ok=True)
        self.safe_ip = ipmi.ip.replace(":", "_")
        self.path = self._path("%Y%m%d" if keep_days else "%Y%m%d-%H%M%S")

    def _path(self, stamp):
        return os.path.join(self.folder, "%s-%s.csv" % (self.safe_ip, time.strftime(stamp)))

    def _log(self, rows):
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            if self.keep_days and self._path("%Y%m%d") != self.path:
                self.path = self._path("%Y%m%d")
                self._prune()
            new = not os.path.exists(self.path)
            with open(self.path, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "kind", "name", "value"])
                w.writerows([now] + r for r in rows)
        except OSError as e:
            with self.lock:
                self.message = T("紀錄檔寫不進去：%s", "The log file can't be written: %s", str(e))

    def _prune(self):
        old = time.strftime("%Y%m%d", time.localtime(time.time() - self.keep_days * 86400))
        for p in glob.glob(os.path.join(glob.escape(self.folder), glob.escape(self.safe_ip) + "-" + "[0-9]" * 8 + ".csv")):
            if p[-12:-4] < old:
                os.remove(p)

    def poll(self):
        try:
            if self.error:  # find out whether the password is the reason, before anything repeats a wrong one
                self.ipmi.mc_info()
            rows = parse_sdr(self.ipmi.run("sdr", "elist", "full")[1])
            if not rows:
                raise IpmiError(T("沒有讀到感測器", "no sensors could be read"))
        except IpmiError as e:
            with self.lock:
                self.error, self.rejected = e.message, isinstance(e, Rejected)
            return False
        with self.lock:
            self.error, self.rejected, self.rows, self.last_ok = "", False, rows, time.time()
            self.history.append({"t": self.last_ok, "mode": self.mode, "percent": self.percent,
                                 "v": {r["name"]: r["value"] for r in rows if r["kind"] != "other"}})
            if len(self.history) > KEEP:
                self.history.pop(0)
                self.first += 1
        self._log([r["kind"], r["name"], "%g" % r["value"]] for r in rows if r["kind"] != "other")
        return True

    def loop(self):
        while not self.stop.is_set():
            started = time.time()
            self.wake.clear()
            ok = self.poll()
            if ok and not self.thresholds:  # slower to read, and they don't change
                try:
                    t = parse_thresholds(self.ipmi.run("sensor", timeout=120)[1])
                    with self.lock:
                        self.thresholds = t or {(None, 0): {}}
                except IpmiError:
                    pass
            self.wake.wait(None if self.rejected else max(1, (self.every if ok else max(self.every, 30)) - (time.time() - started)))

    def poll_percent(self):
        """Read every fan's percentage. Returns False when it must not be tried again."""
        try:
            fans = self.module.percent_reader.fans()
        except (RacadmError, OSError) as e:
            with self.lock:
                self.percents, self.percent_error = {}, message_of(e)
            return not getattr(e, "fatal", False)
        with self.lock:
            self.percents, self.percent_ok, self.percent_error = fans, time.time(), ""
        self._log(["percent", k, v] for k, v in fans.items())
        return True

    def loop_percent(self):
        reader = self.module.percent_reader
        if not reader:
            with self.lock:
                self.percent_error = T("這個廠牌還不能讀百分比", "percentages can't be read from this vendor yet")
            return
        first = True
        while not self.stop.is_set():
            self.wake_percent.clear()
            if not self.poll_percent():
                return
            # Read again soon after the first time, which shows whether the connection can be shared
            self.wake_percent.wait(self.every if reader.shared or first else SLOW)
            first = False

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        self._start_percent()

    def _start_percent(self):
        if not self.percent_thread or not self.percent_thread.is_alive():
            self.percent_thread = threading.Thread(target=self.loop_percent, daemon=True)
            self.percent_thread.start()

    def new_password(self, user, password):
        """Go on with another password, keeping the readings and the control state."""
        for x in (self.ipmi, self.module.percent_reader):
            if x:
                x.user, x._password = user, password
        with self.lock:
            self.rejected = False
        self._start_percent()
        self.refresh()

    def refresh(self):
        self.wake.set()
        self.wake_percent.set()

    def close(self):
        self.stop.set()
        self.refresh()
        if self.module.percent_reader:
            self.module.percent_reader.close()

    def _changed(self):
        """Fans need a few seconds to settle, so read now and once more a little later."""
        self.wake.set()
        t = threading.Timer(6, self.refresh)
        t.daemon = True
        t.start()

    def left_fixed(self):
        """Whether this run changed the fans and has not put them back on automatic."""
        with self.control:
            return self.touched and self.mode != "auto"

    def set_auto(self):
        with self.control:
            self.touched = self.touched or self.module.can_control
            try:
                self.module.set_auto()
            except IpmiError as e:
                with self.lock:
                    self.auto_proven = False
                    self.message = T("恢復自動失敗：%s", "Going back to automatic failed: %s", e.message)
                raise
            with self.lock:
                self.mode, self.percent, self.auto_proven = "auto", None, True
                self.message = T("伺服器已接受恢復自動的指令。", "The server accepted the command to go back to automatic.")
        self._log([["event", "auto", ""]])
        self._changed()

    def set_fixed(self, percent):
        with self.control:
            if self.module.can_control and not self.auto_proven:
                raise Refused(T("請先按一次「恢復自動」，確認這台機器回得去自動，才能固定轉速。",
                                "Press Automatic once first. A fixed speed is allowed only after this machine has shown that it goes back to automatic."))
            try:
                self.module.set_fixed(percent)
            except IpmiError as e:
                with self.lock:
                    # The module tried to go back to automatic. Whether that worked is not certain, so it has to be shown again
                    self.touched, self.mode, self.percent, self.auto_proven = True, "unknown", None, False
                    self.message = e.message
                raise
            with self.lock:
                self.touched, self.mode, self.percent = True, "fixed", percent
                self.message = T("已固定在 %d%%。溫度升高時，風扇不會自己加速。",
                                 "Fixed at %d%%. The fans will not speed up by themselves when it gets hotter.", percent)
        self._log([["event", "fixed", percent]])
        self._changed()

    def state(self, since=None):
        """The current readings. With since, also the history from that serial number on."""
        with self.lock:
            hot, rows = [], []
            for r in self.rows:
                t = self.thresholds.get((r["raw_name"], r["nth"]), {})
                rows.append(dict(r, percent=self.percents.get(r["name"]), **t))
                limit = t.get("warn_max")
                if r["kind"] == "temp" and limit is not None and r["value"] >= limit:
                    hot.append(r["name"])
            m = self.module
            return {"ip": self.ipmi.ip, "user": self.ipmi.user, "vendor": m.vendor, "model": m.identity["model"],
                    "firmware": m.identity["firmware"], "can_control": m.can_control, "reason": m.reason,
                    "auto_proven": self.auto_proven, "mode": self.mode, "percent": self.percent, "message": self.message,
                    "error": self.error, "rejected": self.rejected, "last_ok": self.last_ok, "percent_ok": self.percent_ok if self.percents else None,
                    "percent_error": self.percent_error, "every": self.every, "hot": hot, "rows": rows,
                    "next": self.first + len(self.history),
                    "history": [] if since is None else self.history[max(0, since - self.first):]}
