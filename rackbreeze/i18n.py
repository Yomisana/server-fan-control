# SPDX-License-Identifier: Apache-2.0
"""Messages in Traditional Chinese and English. A message keeps both, and the language is picked when it is shown."""
import os

LANGS = ("zh", "en")


def system_language():
    v = os.environ.get("RACKBREEZE_LANG") or os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    return "zh" if v.lower().startswith("zh") else "en"


class T:
    """T("中文 %s", "English %s", value). Values may be T objects too."""

    def __init__(self, zh, en, *args):
        self.text, self.args = {"zh": zh, "en": en}, args

    def render(self, lang):
        args = tuple(a.render(lang) if isinstance(a, T) else a for a in self.args)
        return self.text[lang] % args if args else self.text[lang]

    def __str__(self):
        return self.render(system_language())


class Problem(Exception):
    """An error with a message for the user."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message

    def __str__(self):
        return str(self.message)


class Refused(Problem):
    """Nothing was sent to the server, because a safety rule or the machine does not allow it."""


def message_of(error):
    return error.message if isinstance(error, Problem) else str(error)
