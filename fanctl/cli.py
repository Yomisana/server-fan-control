# SPDX-License-Identifier: Apache-2.0
import argparse
import getpass
import ipaddress
import os
import signal
import sys
import threading
import webbrowser

from . import __version__, brand, sources
from .hub import Hub
from .i18n import Problem, T
from .ipmi import find_ipmitool, parse_sdr
from .login import Login
from .racadm import Racadm
from .store import LocalStore, ServerStore
from .web import certificate, make_server

WARNING = T("注意：固定轉速不會跟著溫度變化。設太低時，伺服器可能過熱。",
            "Careful: a fixed fan speed does not follow the temperature. If it is too low, the server can overheat.")


def ip_address(s):
    try:
        return str(ipaddress.ip_address(s.strip()))
    except ValueError:
        raise argparse.ArgumentTypeError(str(T("%s 不是 IP 位址", "%s is not an IP address", s)))


def ask_ip(question, blank_ok=False):
    while True:
        s = input(question).strip()
        if not s and blank_ok:
            return ""
        try:
            return ip_address(s)
        except argparse.ArgumentTypeError as e:
            print(e)


def connect(hub, ip, user):
    """Ask for the password and connect, three tries at most. Returns the monitor, or None when it was skipped."""
    for _ in range(3):
        password = getpass.getpass(str(T("%s（%s）的密碼，不會顯示也不會存檔，直接按 Enter 跳過：",
                                         "Password for %s (%s), not shown and not saved. Press Enter to skip: ", ip, user)))
        if not password:
            return None
        print(T("連線中，第一次可能要十幾秒…", "Connecting. The first time can take a while…"))
        try:
            m = hub.monitor(hub.connect(ip, user, password))
        except Problem as e:
            print(e)
            continue
        i = m.module.identity
        print(m.module.vendor, i["model"], i["firmware"])
        print(m.module.reason, end="\n\n")
        return m
    return None


def gather(a, hub, single):
    """Connect each server in turn. With single, stop after one."""
    saved = hub.store.hosts()
    if a.ip:
        saved = [h for h in saved if h["ip"] == a.ip] or [{"ip": a.ip, "user": a.user or ""}]
    elif single and len(saved) > 1:
        ip = ask_ip(str(T("要處理哪一台？輸入 IP（%s）：", "Which server? Enter its IP address (%s): ", "、".join(h["ip"] for h in saved))))
        saved = [h for h in saved if h["ip"] == ip] or [{"ip": ip, "user": ""}]
    todo, done = list(saved), []
    for ip, user, source in a.server:
        print(T("%s：從 %s 讀取並連線…", "%s: reading from %s and connecting…", ip, sources.kind(source)))
        try:
            done.append(hub.monitor(hub.connect(ip, *sources.sign_in(user, source))))
        except Problem as e:
            print(e)
    if a.server:
        return done
    while True:
        if not todo:
            if a.ip or (single and done):
                break
            ip = ask_ip(str(T("再加一台？輸入管理介面的 IP，直接按 Enter 就開始：", "Another server? Enter its management IP address, or press Enter to start: ") if done else
                            T("伺服器管理介面（iDRAC 等）的 IP：", "IP address of the server's management interface (such as iDRAC): ")), bool(done))
            if not ip:
                break
            todo = [{"ip": ip, "user": ""}]
        h = todo.pop(0)
        user = a.user or h["user"] or input(str(T("帳號（直接按 Enter 是 root）：", "User name (press Enter for root): "))).strip() or "root"
        m = connect(hub, h["ip"], user)
        if m:
            done.append(m)
    return done


def report(m):
    percents = {}
    if m.module.percent_reader:
        try:
            percents = m.module.percent_reader.fans()
        except Problem as e:
            print(T("讀不到風扇百分比：%s", "The fan percentages can't be read: %s", e.message))
    for r in parse_sdr(m.ipmi.run("sdr", "elist", "full")[1]):
        if r["kind"] != "other":
            p = "  %3d%%" % percents[r["name"]] if r["name"] in percents else ""
            print("  %-16s %6g %s%s" % (r["name"], r["value"], r["unit"], p))


def ask_restore(hub):
    """Before leaving, ask about every server that is still on a fixed speed."""
    fixed = [m for m in hub.monitors() if m.left_fixed()]
    if not fixed:
        return
    print(T("\n這些伺服器的風扇還是固定轉速，關掉工具後也會維持：%s", "\nThe fans of these servers are still fixed, and stay that way after this tool closes: %s",
            "、".join(m.ipmi.ip for m in fixed)))
    try:
        keep = input(str(T("按 Enter 恢復自動，輸入 k 再按 Enter 維持現狀：", "Press Enter for automatic, or type k and press Enter to keep them fixed: "))).strip().lower() == "k"
    except (EOFError, KeyboardInterrupt):
        keep = False
    if keep:
        print(T("維持現狀。要恢復自動時，再執行一次並加上 --auto。", "Kept. To go back to automatic later, run this again with --auto."))
    else:
        restore(hub)


def restore(hub):
    for ip, error in hub.restore_all():
        if error:
            print(T("%s 恢復自動失敗，風扇可能還是固定轉速：%s", "%s did not go back to automatic, so its fans may still be fixed: %s", ip, error.message), flush=True)
        else:
            print(T("%s 已接受恢復自動的指令。", "%s accepted the command to go back to automatic.", ip), flush=True)


def stop_event(*names):
    """An event that the given signals set."""
    done = threading.Event()
    for n in names:
        if hasattr(signal, n):
            signal.signal(getattr(signal, n), lambda *_: done.set())
    return done


def serve(a):
    """The self-hosted version."""
    done = stop_event("SIGTERM", "SIGINT", "SIGHUP")
    os.makedirs(a.data, exist_ok=True)
    Racadm.known_hosts, Racadm.helper_folder = os.path.join(a.data, "known_hosts"), a.data
    store = ServerStore(a.data)
    login = Login(store)
    hub = Hub(store, a.every, os.path.join(a.data, "logs"), a.keep_days, a.port, a.ssh_port, a.server)
    sources.token_file = a.op_token
    hub.stop_note = (T("這個服務正常停止時，會把它固定過的風扇恢復自動。當機或斷電時沒有機會恢復，轉速會維持固定。",
                       "When this service is stopped normally, it puts the fans it fixed back on automatic. After a crash or power loss it can't, and they stay fixed.")
                     if a.on_stop == "auto" else
                     T("這個服務停止後，轉速會維持固定。", "The fans stay fixed after this service stops."))
    server, _ = make_server(hub, login, ("", a.listen), None if a.http else certificate(a.data))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hub.start_sources()
    print("%s %s, port %d (%s)" % (T(*brand.NAME), __version__, a.listen, "http" if a.http else "https"))
    if login.code:
        print(T("第一次使用：打開網頁，輸入這個設定碼：%s", "First start: open the page and enter this setup code: %s", login.code))
    sys.stdout.flush()
    try:
        done.wait()
        server.shutdown()
        if a.on_stop == "auto":
            restore(hub)
        return 0
    finally:
        hub.close()


def main(argv=None):
    p = argparse.ArgumentParser(prog="fanctl", description=str(T(
        "伺服器風扇工具。不加選項會在這台電腦上打開網頁畫面。", "Server fan control. Without options it opens the page on this computer.")))
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--ip", type=ip_address, help=str(T("只連這一台的管理介面", "connect only this management IP address")))
    p.add_argument("--user", help=str(T("帳號", "user name")))
    p.add_argument("--server", action="append", nargs=3, default=[], metavar=("IP", "USER", "SOURCE"), help=str(T(
        "一台主機，密碼從 SOURCE 讀：檔案的完整路徑，或 1Password 的 op://保險庫/項目/欄位。USER 可以直接寫帳號，也可以用同樣的來源。可以重複",
        "a server whose password is read from SOURCE: the full path of a file, or op://vault/item/field for 1Password. USER is a user name or a source of the same kind. Can be repeated")))
    p.add_argument("--port", type=int, default=623, help=str(T("IPMI 連接埠，預設 623", "IPMI port, 623 by default")))
    p.add_argument("--ssh-port", type=int, default=22, help=str(T("讀 Dell 風扇百分比用的 ssh 連接埠，預設 22", "ssh port for reading Dell fan percentages, 22 by default")))
    p.add_argument("--every", type=int, default=10, help=str(T("幾秒讀一次，預設 10，最少 5", "seconds between readings, 10 by default and 5 at least")))
    p.add_argument("--no-browser", action="store_true", help=str(T("只印出網址，不打開瀏覽器", "print the address without opening a browser")))
    g = p.add_mutually_exclusive_group()
    g.add_argument("--status", action="store_true", help=str(T("印一次讀數就結束", "print the readings once and exit")))
    g.add_argument("--auto", action="store_true", help=str(T("恢復自動就結束", "go back to automatic and exit")))
    g.add_argument("--forget", type=ip_address, metavar="IP", help=str(T("把一台主機從清單移除", "remove a server from the list")))
    g.add_argument("--serve", action="store_true", help=str(T("自架模式，要登入，給內部網路的其他裝置用", "self-hosted mode with a login, for other devices on the LAN")))
    s = p.add_argument_group("--serve")
    s.add_argument("--listen", type=int, default=8443, metavar="PORT", help=str(T("網頁的連接埠，預設 8443", "port of the page, 8443 by default")))
    s.add_argument("--data", default=os.path.expanduser("~/.server-fan-control"), metavar="FOLDER", help=str(T("存放設定和紀錄的資料夾", "folder for settings and logs")))
    s.add_argument("--http", action="store_true", help=str(T("不加密，只在前面有 HTTPS 代理時使用", "no encryption, only for use behind an HTTPS proxy")))
    s.add_argument("--on-stop", choices=("auto", "keep"), default="auto", help=str(T("服務停止時恢復自動，或維持固定", "when the service stops: go back to automatic, or keep the fixed speed")))
    s.add_argument("--keep-days", type=int, default=30, help=str(T("紀錄保留幾天，預設 30", "days to keep the logs, 30 by default")))
    s.add_argument("--op-token", default=sources.token_file, metavar="FILE", help=str(T("1Password 服務帳號權杖的檔案，預設 %s", "file with the token of a 1Password service account, %s by default", sources.token_file)))
    a = p.parse_args(argv)
    for s in a.server:
        try:
            s[0] = ip_address(s[0])
        except argparse.ArgumentTypeError as e:
            p.error(str(e))
        for source in s[1:] if sources.is_source(s[1]) else s[2:]:
            if not sources.valid(source):
                p.error(str(T("%s 不是檔案的完整路徑，也不是 op://保險庫/項目/欄位", "%s is not the full path of a file or op://vault/item/field", source)))
    if len({s[0] for s in a.server}) != len(a.server):
        p.error(str(T("--server 有重複的 IP", "--server has the same IP address twice")))
    if a.forget:
        LocalStore().delete(a.forget)
        return 0
    try:
        find_ipmitool()
        if a.serve:
            return serve(a)
    except Problem as e:
        print(e)
        return 1
    hub = Hub(LocalStore(), a.every, port=a.port, ssh_port=a.ssh_port)
    try:
        monitors = gather(a, hub, a.status or a.auto)
        if not monitors:
            print(T("沒有連上任何主機。", "No server was connected."))
            return 1
        if a.auto or a.status:
            if a.auto:
                monitors[0].set_auto()
                print(monitors[0].message)
            report(monitors[0])
            return 0
        server, key = make_server(hub)
        done = stop_event("SIGTERM", "SIGHUP")  # nobody is there to answer when the terminal window closes
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = "http://127.0.0.1:%d/?k=%s" % (server.server_address[1], key)
        print(WARNING)
        print(T("\n畫面在這裡，只有這台電腦打得開：\n%s\n紀錄檔在 %s\n按 Ctrl-C 結束。",
                "\nThe page is here, for this computer only:\n%s\nLogs are in %s\nPress Ctrl-C to stop.", url, monitors[0].folder), flush=True)
        if not a.no_browser:
            webbrowser.open(url)
        try:
            done.wait()
        except KeyboardInterrupt:
            server.shutdown()
            ask_restore(hub)
        return 0
    except (KeyboardInterrupt, EOFError):
        print()
        return 1
    except Problem as e:
        print(e)
        return 1
    finally:
        hub.close()
