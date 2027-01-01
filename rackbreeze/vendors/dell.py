# SPDX-License-Identifier: Apache-2.0
# The three raw commands come from dell_fans_controller by jiafeng5513 and cw1997 (Apache-2.0). See NOTICE.
"""Dell PowerEdge.

  0x30 0x30 0x01 0x01        automatic
  0x30 0x30 0x01 0x00        automatic off
  0x30 0x30 0x02 0xff 0xNN   all fans at NN percent
"""
import re

from ..i18n import T
from ..ipmi import IpmiError
from ..racadm import Racadm
from .base import Readonly


class Dell(Readonly):
    VENDOR_IDS = (674,)

    def __init__(self, ipmi, identity):
        super().__init__(ipmi, identity)
        self.percent_reader = Racadm(ipmi.ip, ipmi.user, ipmi._password, ipmi.ssh_port)

    def check(self):
        model, fw = self.identity["model"], self.identity["firmware"]
        # The second digit is the generation: R710 is 11G, R720 is 12G. Blades (M, FC) are cooled by their chassis
        m = re.search(r"PowerEdge [RT]\d([1-9])0(?![0-9])", model)
        v = re.match(r"(\d+)\.(\d+)", fw)
        if not m or not v:
            return False, T("認不出這台 Dell 的型號或韌體是否支援調速，所以只顯示數據。",
                            "It is not clear that this Dell model and firmware support fan control, so it is read-only.")
        gen, ver = int(m.group(1)) + 10, (int(v.group(1)), int(v.group(2)))
        if gen in (11, 12, 13) and ver[0] in (1, 2):
            return True, T("%dG 的 Dell，韌體 %s，支援調速。", "Dell %dG, firmware %s: fan control is supported.", gen, fw)
        if gen == 14 and (3, 0) <= ver <= (3, 30):
            return True, T("14G 的 Dell，韌體 %s，支援調速。更新到 3.34 以後就不能調了。",
                           "Dell 14G, firmware %s: fan control is supported, but firmware 3.34 and later removes it.", fw)
        if gen == 14 and ver > (3, 30):
            return False, T("iDRAC9 從韌體 3.34.34.34 起不接受調速指令，這台是 %s，所以只顯示數據。",
                            "iDRAC9 refuses fan commands from firmware 3.34.34.34. This one has %s, so it is read-only.", fw)
        return False, T("沒有這個型號和韌體（%s，%s）可以調速的紀錄，所以只顯示數據。",
                        "Fan control is not known to work on this model and firmware (%s, %s), so it is read-only.", model, fw)

    def set_auto(self):
        if not self.can_control:
            return super().set_auto()
        self.ipmi.raw(0x30, 0x30, 0x01, 0x01)

    def set_fixed(self, percent):
        if not self.can_control:
            return super().set_fixed(percent)
        if isinstance(percent, bool) or not isinstance(percent, int) or not 0 <= percent <= 100:
            raise ValueError("percent")
        try:
            self.ipmi.raw(0x30, 0x30, 0x01, 0x00)
            self.ipmi.raw(0x30, 0x30, 0x02, 0xFF, percent)
        except IpmiError as e:
            # Automatic may already be off without a speed being set, so go back to automatic at once
            try:
                self.set_auto()
            except IpmiError as e2:
                raise IpmiError(T("調速失敗（%s），恢復自動也失敗（%s）。請立刻檢查風扇，並到 iDRAC 網頁確認散熱。",
                                  "Setting the speed failed (%s), and so did going back to automatic (%s). Check the fans now, and the cooling page in the iDRAC.",
                                  e.message, e2.message))
            raise IpmiError(T("調速失敗，已恢復自動：%s", "Setting the speed failed, and the fans are back on automatic: %s", e.message))
