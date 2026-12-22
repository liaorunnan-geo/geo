# -*- coding: utf-8 -*-
"""GEO 浏览器发布子Agent 的 Windows 本地上传助手（仅用标准库 + ctypes，无第三方依赖）。

解决的痛点：browser skill 的坐标点击不一定被浏览器视为「用户激活」，点击 <input type=file>
触发的「本地上传」按钮时系统文件对话框不会弹出；本工具用 Win32 API 完成：
  - focus      把 Chrome 窗口提到最前（SetForegroundWindow + AttachThreadInput 兜底）
  - native-click  真实鼠标点击（mouse_event），可触发系统文件对话框
  - probe      探测当前 #32770 文件对话框窗口
  - choose-file 向文件对话框填入路径并确认（WM_SETTEXT + BM_CLICK），无需键盘输入/不受输入法影响
  - rect       查看窗口/客户区坐标（便于把标签页截图坐标换算成屏幕坐标）

用法（子Agent 在 SKILL.md 流程中调用）:
  python tools/browser_upload_helper.py rect --pid 21100
  python tools/browser_upload_helper.py focus --pid 21100
  python tools/browser_upload_helper.py native-click 1430 85 --pid 21100
  python tools/browser_upload_helper.py choose-file "C://path//cover.png"
"""
import argparse
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_SETTEXT = 0x000C
WM_COMMAND = 0x0111
BM_CLICK = 0x00F5
IDOK = 1
WM_GETTEXT = 0x000D
WM_GETTEXTLENGTH = 0x000E


def _proc_name(pid: int) -> str:
    try:
        k32 = kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(600)
        n = wintypes.DWORD(600)
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            k32.CloseHandle(h)
            return os.path.basename(buf.value)
        k32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _enum_windows():
    rows = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lparam):
        rows.append(hwnd)
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return rows


def _enum_children(hwnd):
    kids = []
    EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, l):
        kids.append(h)
        return True

    user32.EnumChildWindows(wintypes.HWND(hwnd), EnumProc(cb), 0)
    return kids


def _class_name(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value


def _window_text(hwnd):
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 512)
    return buf.value


def _pid(hwnd):
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def _rect(hwnd):
    r = wintypes.RECT()
    user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _client_rect(hwnd):
    r = wintypes.RECT()
    user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(r))
    return r.right - r.left, r.bottom - r.top


def _screen_to_client(hwnd, x, y):
    pt = wintypes.POINT(int(x), int(y))
    user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(pt))
    return pt.x, pt.y


def cmd_windows(_args):
    fg = user32.GetForegroundWindow()
    out = []
    for h in _enum_windows():
        if not user32.IsWindowVisible(h):
            continue
        cls = _class_name(h)
        if cls not in ("Chrome_WidgetWin_1", "Chrome_WidgetWin_0"):
            continue
        pid = _pid(h)
        name = _proc_name(pid)
        if "chrome" not in (name or "").lower() and "msedge" not in (name or "").lower():
            continue
        t = _window_text(h)
        l, tp, r, b = _rect(h)
        out.append({"hwnd": h, "pid": pid, "proc": name, "class": cls, "title": t[:80],
                    "rect": [l, tp, r, b], "foreground": (h == fg)})
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_rect(args):
    h = _pick_window(args.pid, args.hwnd)
    if not h:
        print(json.dumps({"ok": False, "error": "no chrome window found"}))
        return 2
    wl, wt, wr, wb = _rect(h)
    cw, ch = _client_rect(h)
    # client origin in screen coords
    cl, ct = _screen_to_client(h, 0, 0)  # wrong direction; compute via ClientToScreen
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(wintypes.HWND(h), ctypes.byref(pt))
    print(json.dumps({"ok": True, "hwnd": h, "pid": _pid(h), "title": _window_text(h)[:80],
                      "window_rect": [wl, wt, wr, wb], "client_size": [cw, ch],
                      "client_origin_screen": [pt.x, pt.y]}, ensure_ascii=False))
    return 0


def _pick_window(pid=None, hwnd=None):
    if hwnd:
        return int(hwnd)
    cands = []
    for h in _enum_windows():
        if not user32.IsWindowVisible(h):
            continue
        if pid and _pid(h) != int(pid):
            continue
        cls = _class_name(h)
        if cls == "Chrome_WidgetWin_1":
            cands.append(h)
    if not cands:
        return 0
    # prefer the one owning a real title (browser window with tabs)
    fg = user32.GetForegroundWindow()
    for h in cands:
        if h == fg:
            return h
    return cands[0]


def _foreground_lock_bypass(hwnd):
    """Windows 前台窗口锁：AttachThreadInput + 发送 ALT 键是常用绕过方式。"""
    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(wintypes.HWND(fg), None) if fg else 0
    my_tid = kernel32.GetCurrentThreadId()
    tgt_tid = user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None)
    try:
        if fg_tid and fg_tid != my_tid:
            user32.AttachThreadInput(my_tid, fg_tid, True)
        if tgt_tid and tgt_tid != my_tid:
            user32.AttachThreadInput(my_tid, tgt_tid, True)
        # Alt key press can make SetForegroundWindow succeed
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        if user32.IsIconic(wintypes.HWND(hwnd)):
            user32.ShowWindow(wintypes.HWND(hwnd), 9)   # SW_RESTORE：仅最小化时恢复
        user32.BringWindowToTop(wintypes.HWND(hwnd))
        ok = bool(user32.SetForegroundWindow(wintypes.HWND(hwnd)))
        try:
            user32.SwitchToThisWindow(wintypes.HWND(hwnd), True)
        except Exception:
            pass
        return ok
    finally:
        try:
            if fg_tid and fg_tid != my_tid:
                user32.AttachThreadInput(my_tid, fg_tid, False)
            if tgt_tid and tgt_tid != my_tid:
                user32.AttachThreadInput(my_tid, tgt_tid, False)
        except Exception:
            pass


def cmd_focus(args):
    h = _pick_window(args.pid, args.hwnd)
    if not h:
        print(json.dumps({"ok": False, "error": "no chrome window found"}))
        return 2
    ok = _foreground_lock_bypass(h)
    time.sleep(0.3)
    fg = user32.GetForegroundWindow()
    res = {"ok": bool(fg == h or ok), "hwnd": h, "title": _window_text(h)[:80],
           "foreground_now_is_target": fg == h}
    print(json.dumps(res, ensure_ascii=False))
    return 0 if res["ok"] else 1


def cmd_maximize(args):
    h = _pick_window(args.pid, args.hwnd)
    if not h:
        print(json.dumps({"ok": False, "error": "no chrome window found"}))
        return 2
    user32.ShowWindow(wintypes.HWND(h), 3)  # SW_MAXIMIZE
    time.sleep(0.3)
    r = _rect(h)
    print(json.dumps({"ok": True, "hwnd": h, "rect": list(r)}, ensure_ascii=False))
    return 0


def cmd_native_click(args):
    h = _pick_window(args.pid, args.hwnd)
    if h and not args.no_focus and user32.GetForegroundWindow() != h:
        _foreground_lock_bypass(h)
        time.sleep(0.35)
    x, y = int(args.x), int(args.y)
    if args.client:
        # coordinates are in tab viewport (client area of Chrome window): convert to screen
        pt = wintypes.POINT(x, y)
        user32.ClientToScreen(wintypes.HWND(h), ctypes.byref(pt))
        x, y = pt.x, pt.y
    user32.SetCursorPos(x, y)
    time.sleep(0.08)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
    time.sleep(0.06)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
    print(json.dumps({"ok": True, "screen_xy": [x, y], "hwnd": h}, ensure_ascii=False))
    return 0


def _list_dialogs(wait_s=0.0):
    deadline = time.time() + max(0.0, wait_s)
    while True:
        rows = []
        for h in _enum_windows():
            if not user32.IsWindowVisible(h):
                continue
            cls = _class_name(h)
            if cls == "#32770":
                rows.append({"hwnd": h, "title": _window_text(h), "pid": _pid(h), "proc": _proc_name(_pid(h))})
        if rows or time.time() >= deadline:
            return rows
        time.sleep(0.25)


def cmd_probe(args):
    rows = _list_dialogs(wait_s=args.wait)
    print(json.dumps(rows, ensure_ascii=False, indent=2))
    return 0


def _set_text(hwnd, text: str):
    buf = ctypes.create_unicode_buffer(text)
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, wintypes.LPARAM]
    lp = ctypes.cast(buf, ctypes.c_void_p).value or 0
    r = user32.SendMessageW(wintypes.HWND(hwnd), WM_SETTEXT, 0, lp)
    return bool(r)


def cmd_choose_file(args):
    path = os.path.abspath(args.path)
    if not os.path.isfile(path):
        print(json.dumps({"ok": False, "error": f"file not found: {path}"}, ensure_ascii=False))
        return 2
    deadline = time.time() + args.wait
    dialog = None
    dialogs = []
    while time.time() < deadline:
        dialogs = _list_dialogs()
        if args.hwnd:
            for d in dialogs:
                if d["hwnd"] == int(args.hwnd):
                    dialog = d
                    break
        else:
            # prefer dialogs owned by chrome/msedge
            for d in dialogs:
                if "chrome" in (d["proc"] or "").lower() or "msedge" in (d["proc"] or "").lower():
                    dialog = d
                    break
        if dialog:
            break
        time.sleep(0.25)
    if not dialog:
        print(json.dumps({"ok": False, "error": "no file dialog (#32770) found",
                          "dialogs_seen": dialogs}, ensure_ascii=False))
        return 3

    h_dlg = dialog["hwnd"]
    # Bring dialog to front
    try:
        user32.SetForegroundWindow(wintypes.HWND(h_dlg))
    except Exception:
        pass

    kids = _enum_children(h_dlg)
    edits, buttons = [], []
    for k in kids:
        cls = _class_name(k)
        cid = user32.GetDlgCtrlID(wintypes.HWND(k))
        t = _window_text(k)
        if cls == "Edit":
            edits.append((k, cid, t))
        elif cls == "Button":
            buttons.append((k, cid, t))

    # 1) choose filename edit: id 1148 (0x47C) preferred, else the last visible Edit or one whose parent chain is ComboBox
    target_edit = None
    for k, cid, t in edits:
        if cid == 1148:
            target_edit = k
            break
    if target_edit is None:
        for k, cid, t in edits:
            # parent combo box?
            parent = user32.GetParent(wintypes.HWND(k))
            if parent and _class_name(parent) in ("ComboBox", "ComboBoxEx32"):
                target_edit = k
                break
    if target_edit is None and edits:
        target_edit = edits[-1][0]
    if target_edit is None:
        print(json.dumps({"ok": False, "error": "filename edit control not found in dialog",
                          "dialog": dialog, "children": [(_class_name(k), user32.GetDlgCtrlID(wintypes.HWND(k)), _window_text(k)[:40]) for k in kids][:30]}, ensure_ascii=False))
        return 4

    ok_text = _set_text(target_edit, path)
    time.sleep(0.15)

    # 2) press OK button (id 1 / text 打开/确定/保存/Open)
    ok_btn = None
    for k, cid, t in buttons:
        if cid == IDOK:
            ok_btn = k
            break
    if ok_btn is None:
        for k, cid, t in buttons:
            if t and (t.replace("&", "").startswith("打开") or t.replace("&", "").startswith("确定")
                      or t.lower().startswith("open") or t.replace("&", "").startswith("保存")):
                ok_btn = k
                break
    if ok_btn is not None:
        user32.PostMessageW(wintypes.HWND(ok_btn), BM_CLICK, 0, 0)
    else:
        user32.PostMessageW(wintypes.HWND(h_dlg), WM_COMMAND, IDOK, 0)

    # 3) verify dialog closed
    closed = False
    for _ in range(30):
        time.sleep(0.2)
        if not user32.IsWindow(wintypes.HWND(h_dlg)):
            closed = True
            break
        if not user32.IsWindowVisible(wintypes.HWND(h_dlg)):
            closed = True
            break
    res = {"ok": closed, "dialog": dialog, "path_set": ok_text, "path": path,
           "closed": closed, "ok_button": bool(ok_btn)}
    if not closed:
        # try Enter key as fallback
        user32.PostMessageW(wintypes.HWND(h_dlg), 0x0100, 0x0D, 0)
        user32.PostMessageW(wintypes.HWND(h_dlg), 0x0101, 0x0D, 0)
        time.sleep(0.5)
        res["closed_after_enter"] = not bool(user32.IsWindowVisible(wintypes.HWND(h_dlg)))
    print(json.dumps(res, ensure_ascii=False))
    return 0 if closed else 5


def main():
    ap = argparse.ArgumentParser(description="GEO browser upload helper (Windows)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("windows"); p.set_defaults(func=cmd_windows)
    p = sub.add_parser("rect"); p.add_argument("--pid", type=int); p.add_argument("--hwnd", type=int); p.set_defaults(func=cmd_rect)
    p = sub.add_parser("focus"); p.add_argument("--pid", type=int); p.add_argument("--hwnd", type=int); p.set_defaults(func=cmd_focus)
    p = sub.add_parser("probe"); p.add_argument("--wait", type=float, default=0.0); p.set_defaults(func=cmd_probe)
    p = sub.add_parser("maximize"); p.add_argument("--pid", type=int); p.add_argument("--hwnd", type=int); p.set_defaults(func=cmd_maximize)
    p = sub.add_parser("native-click")
    p.add_argument("x", type=int); p.add_argument("y", type=int)
    p.add_argument("--pid", type=int); p.add_argument("--hwnd", type=int)
    p.add_argument("--client", action="store_true", help="x,y are tab viewport coords (client area)")
    p.add_argument("--no-focus", action="store_true")
    p.set_defaults(func=cmd_native_click)
    p = sub.add_parser("choose-file")
    p.add_argument("path"); p.add_argument("--wait", type=float, default=8.0)
    p.add_argument("--hwnd", type=int); p.add_argument("--pid", type=int)
    p.set_defaults(func=cmd_choose_file)

    args = ap.parse_args()
    rc = args.func(args)
    sys.exit(rc if isinstance(rc, int) else 0)


if __name__ == "__main__":
    main()
