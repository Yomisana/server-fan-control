# SPDX-License-Identifier: Apache-2.0
"""Where the password of a server comes from, when nobody types it.

A source is the full path of a file, such as a Docker secret, or a 1Password secret reference: op://vault/item/field.
It is set when the service starts and never from the web page, so that somebody with the login can't send a secret elsewhere.
"""
import os
import re
import shutil
import subprocess
import tempfile

from .i18n import Problem, T

token_file = "/run/secrets/op_token"  # the access token of a 1Password service account


def valid(source):
    return bool(re.match(r"op://[^/]+/[^/]+/[^/]+", source)) or os.path.isabs(source)


def kind(source):
    return "1Password" if source.startswith("op://") else "file"


def _file(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(5000).rstrip("\r\n")
    except (OSError, ValueError) as e:
        raise Problem(T("讀不到檔案 %s：%s", "The file %s can't be read: %s", path, getattr(e, "strerror", None) or "not text"))


def _op(reference):
    tool = shutil.which("op")
    if not tool:
        raise Problem(T("找不到 1Password 的 op 指令。", "The op command of 1Password was not found."))
    cmd, env, folder = [tool, "read", "--no-newline", reference], dict(os.environ), None
    if os.path.exists(token_file):  # without it, op uses the 1Password app on this computer
        env["OP_SERVICE_ACCOUNT_TOKEN"] = _file(token_file)
        folder = tempfile.mkdtemp(prefix="op")
        cmd += ["--cache=false", "--config", folder]
    try:
        r = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
    except subprocess.TimeoutExpired:
        raise Problem(T("1Password 太久沒有回應。", "1Password took too long to answer."))
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)
    if r.returncode != 0:
        lines = r.stderr.decode("utf-8", "replace").strip().splitlines() or ["op exit code %d" % r.returncode]
        if "DecodeSACredentials" in lines[-1]:  # its own words can hold a piece of the token
            raise Problem(T("%s 裡的內容不是有效的 1Password 服務帳號權杖。", "%s does not hold a valid 1Password service account token.", token_file))
        raise Problem(T("1Password 沒有給密碼：%s", "1Password gave no password: %s", re.sub(r"^\[ERROR\] \S+ \S+ ", "", lines[-1])))
    return r.stdout.decode("utf-8", "replace")


def read(source):
    """Return the password, or raise Problem. Nothing is kept."""
    return _op(source) if source.startswith("op://") else _file(source)
