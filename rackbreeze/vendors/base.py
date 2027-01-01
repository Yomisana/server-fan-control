# SPDX-License-Identifier: Apache-2.0
"""The read-only fallback, and the base class of the vendor modules."""
from ..i18n import Refused, T

# IANA enterprise numbers
NAMES = {2: "IBM", 11: "HP", 343: "Intel", 674: "Dell", 2011: "Huawei", 2623: "ASUS", 5771: "Cisco",
         10876: "Supermicro", 15370: "Gigabyte", 19046: "Lenovo", 47196: "HPE"}


class Readonly:
    VENDOR_IDS = ()

    def __init__(self, ipmi, identity):
        self.ipmi, self.identity = ipmi, identity
        self.vendor = NAMES.get(identity["vendor_id"]) or T("不認得的廠牌", "Unknown vendor")
        self.can_control, self.reason = self.check()
        self.percent_reader = None  # an object with fans(), shared and close(), or None when percentages can't be read

    def check(self):
        """Return (can the fans be controlled, the reason to show)."""
        return False, T("這個廠牌還沒有調速模組，所以只顯示數據。", "There is no control module for this vendor yet, so it is read-only.")

    def set_auto(self):
        raise Refused(self.reason)

    def set_fixed(self, percent):
        raise Refused(self.reason)
