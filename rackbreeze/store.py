# SPDX-License-Identifier: Apache-2.0
"""What is kept on disk.

LocalStore, for the version that runs on your own computer, keeps IP addresses and user names, never a password.

ServerStore, for the self-hosted version, also keeps a one-way hash of the login password and, only for servers where
the user chose it, the user name and the BMC password. The passwords are encrypted with a key made from the login password. That key is
held in memory only, so after a restart the saved passwords can be read only once somebody has logged in.
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import threading

try:
    from cryptography.fernet import Fernet, InvalidToken  # used only to save BMC passwords in the self-hosted version
except ImportError:
    Fernet = None

ROUNDS = 600000


def write_private(path, data):
    """Replace a file in one step, readable by its owner only."""
    tmp = "%s.%s" % (path, secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(data)
    os.replace(tmp, path)


class LocalStore:
    can_remember = False

    def __init__(self, path=None):
        self.path = path or os.path.expanduser("~/.rackbreeze.json")
        self.lock = threading.Lock()
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
            if not isinstance(self.data, dict):
                raise ValueError
        except (OSError, ValueError):
            self.data = {}
        if "hosts" not in self.data:  # the first version kept one server
            self.data = {"hosts": [self.data] if self.data.get("ip") else []}
        self.data["hosts"] = [h for h in self.data["hosts"] if isinstance(h, dict) and h.get("ip") and isinstance(h.get("user"), str)]

    def save(self):
        write_private(self.path, json.dumps(self.data, indent=1))

    def hosts(self):
        return [{"ip": h["ip"], "user": h["user"], "saved": bool(h.get("secret"))} for h in self.data["hosts"]]

    def put(self, ip, user, password=None):
        with self.lock:
            h = {"ip": ip, "user": user}
            if password is not None and self.can_remember:
                h["secret"] = self.encrypt(password)
            old = [x["ip"] for x in self.data["hosts"]]
            if ip in old:
                self.data["hosts"][old.index(ip)] = h
            else:
                self.data["hosts"].append(h)
            self.save()

    def delete(self, ip):
        with self.lock:
            self.data["hosts"] = [h for h in self.data["hosts"] if h["ip"] != ip]
            self.save()


class ServerStore(LocalStore):
    can_remember = Fernet is not None

    def __init__(self, folder):
        os.makedirs(folder, exist_ok=True)
        self.folder, self.key = folder, None
        path, old = os.path.join(folder, "rackbreeze.json"), os.path.join(folder, "fanctl.json")
        if os.path.exists(old) and not os.path.exists(path):  # the name before 0.4.0
            os.replace(old, path)
        super().__init__(path)

    def put(self, ip, user, password=None):
        super().put(ip, user if password is not None else "", password)  # without a password to keep, only the address is kept

    def has_login(self):
        return "login" in self.data

    @staticmethod
    def _derive(password, salt, rounds):
        master = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), rounds)
        return (hmac.new(master, b"login", "sha256").hexdigest(),
                base64.urlsafe_b64encode(hmac.new(master, b"saved passwords", "sha256").digest()))

    def set_login(self, password):
        with self.lock:
            salt = secrets.token_hex(16)
            check, self.key = self._derive(password, salt, ROUNDS)
            for h in self.data["hosts"]:
                h.pop("secret", None)  # encrypted with the old key, if there is any
            self.data["login"] = {"salt": salt, "rounds": ROUNDS, "check": check}
            self.save()

    def check_login(self, password):
        d = self.data["login"]
        check, key = self._derive(password, d["salt"], d["rounds"])
        if not hmac.compare_digest(check, d["check"]):
            return False
        self.key = key
        return True

    def _box(self):
        return Fernet(self.key)

    def encrypt(self, password):
        return self._box().encrypt(password.encode("utf-8")).decode("ascii")

    def password(self, ip):
        """The saved password, or None. Needs a login since the last start."""
        secret = next((h.get("secret") for h in self.data["hosts"] if h["ip"] == ip), None)
        if not secret or not self.key or not self.can_remember:
            return None
        try:
            return self._box().decrypt(secret.encode("ascii")).decode("utf-8")
        except InvalidToken:
            return None
