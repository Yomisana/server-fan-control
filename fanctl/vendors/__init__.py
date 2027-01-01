# SPDX-License-Identifier: Apache-2.0
"""One module per vendor. To add one, subclass Readonly and list it in MODULES.

A machine is read-only unless its module's check() returns True, and no control command is ever sent to a read-only machine.
"""
from .base import Readonly
from .dell import Dell

MODULES = [Dell]


def pick(ipmi, identity):
    for cls in MODULES:
        if identity["vendor_id"] in cls.VENDOR_IDS:
            return cls(ipmi, identity)
    return Readonly(ipmi, identity)
