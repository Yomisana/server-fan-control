# SPDX-License-Identifier: Apache-2.0
"""Login of the self-hosted version: first-start setup, password check, sessions, and a brake on guessing."""
import hmac
import secrets
import threading
import time

from .i18n import Refused, T

MIN_LENGTH = 10
TRIES, PAUSE = 5, 60                      # wrong tries in a row from one address, then seconds to wait
IDLE, LONGEST = 12 * 3600, 7 * 24 * 3600  # seconds until a session ends


class Login:
    def __init__(self, store):
        self.store, self.lock = store, threading.Lock()
        self.sessions, self.wrong = {}, {}
        self.code = None
        if not store.has_login():
            letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
            self.code = "-".join("".join(secrets.choice(letters) for _ in range(4)) for _ in range(3))

    def _guard(self, client):
        count, until = self.wrong.get(client, (0, 0))
        left = int(until - time.time()) + 1
        if until > time.time():
            raise Refused(T("試錯太多次，請等 %d 秒再試。", "Too many wrong tries. Wait %d seconds.", left))

    def _missed(self, client):
        count = self.wrong.get(client, (0, 0))[0] + 1
        if len(self.wrong) > 1000:
            self.wrong.clear()
        self.wrong[client] = (0, time.time() + PAUSE) if count >= TRIES else (count, 0)

    def _open(self, client):
        self.wrong.pop(client, None)
        now, token = time.time(), secrets.token_urlsafe(32)
        self.sessions = {k: s for k, s in self.sessions.items() if self._alive(s, now)}
        self.sessions[token] = {"csrf": secrets.token_urlsafe(24), "since": now, "seen": now}
        return token

    @staticmethod
    def _alive(s, now):
        return now - s["seen"] < IDLE and now - s["since"] < LONGEST

    # The lock is held while a password is checked, so that guesses are checked one at a time

    def setup(self, client, code, password):
        with self.lock:
            if self.code is None:
                raise Refused(T("已經設定過了，請直接登入。", "This is already set up. Log in instead."))
            self._guard(client)
            if not isinstance(code, str) or not hmac.compare_digest(code.strip().upper().encode(), self.code.encode()):
                self._missed(client)
                raise Refused(T("設定碼不對。", "The setup code is wrong."))
            if not isinstance(password, str) or not MIN_LENGTH <= len(password) <= 200:
                raise Refused(T("密碼至少要 %d 個字。", "Use at least %d characters.", MIN_LENGTH))
            self.store.set_login(password)
            self.code = None
            return self._open(client)

    def login(self, client, password):
        with self.lock:
            if self.code is not None:
                raise Refused(T("還沒有設定登入密碼。", "No login password is set yet."))
            self._guard(client)
            if not isinstance(password, str) or len(password) > 200 or not self.store.check_login(password):
                self._missed(client)
                raise Refused(T("密碼不對。", "Wrong password."))
            return self._open(client)

    def session(self, token):
        with self.lock:
            s = self.sessions.get(token or "")
            now = time.time()
            if not s or not self._alive(s, now):
                return None
            s["seen"] = now
            return s

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)
