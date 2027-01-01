"""Fill the agent composer and press send, using UI Automation.

The sequence matches AI Remote: focus the process window, refuse to cover a
real draft, paste into web composers, then click the unique Send button.
"""
import os
from pathlib import Path
import shutil
import sys
import time

from .profiles import is_placeholder, profile_for_process, resolve_profile, with_overrides
from .shortcut import apps_target


class TargetWindowMissing(RuntimeError):
    pass


def exe_name_for(launch_path):
    from .shortcut import resolve_exe_name
    return resolve_exe_name(launch_path)


def profile_for_task(task):
    launch = (task.get("launch_path") or "").strip().strip('"')
    exe_name = exe_name_for(launch)
    matched = profile_for_process(exe_name)
    agent = task.get("agent") or ""
    if agent in ("chatgpt", "claude", "antigravity") and matched and matched.key != agent:
        raise RuntimeError(f"捷徑是 {matched.label}，但選擇的是另一個 Agent")
    try:
        profile = resolve_profile(agent, exe_name or "", task.get("new_chat_keys") or "")
    except ValueError as error:
        raise RuntimeError(str(error)) from error
    return with_overrides(profile, (task.get("input_name") or "").strip(),
                          (task.get("send_name") or "").strip()), launch


def deliver(task):
    if sys.platform != "win32":
        raise RuntimeError("送出 prompt 需要 Windows")
    prompt = task.get("prompt") or ""
    if not prompt.strip():
        raise RuntimeError("Prompt 是空的")
    import pythoncom
    pythoncom.CoInitialize()
    notes = []
    try:
        profile, launch = profile_for_task(task)
        title = task.get("window_name") or ""
        window = ensure_window(profile, launch, title, notes)
        focus_window(window)
        if task.get("mode") == "new":
            open_new_conversation(window, profile, notes)
            time.sleep(0.6)
            window = find_window(profile, title)
            focus_window(window)
        edit, window = wait_input(window, profile, notes, title)
        refuse_other_draft(profile, window, edit, prompt)
        set_control_value(edit, prompt, window, keyboard=profile.paste_with_keyboard)
        notes.append("已填入 prompt")
        notes.append(click_send(window, edit, profile))
        result = "\n".join(notes)
        del edit, window
        return result
    finally:
        pythoncom.CoUninitialize()


def inspect_target(task):
    """Read the window and controls. Does not type or launch."""
    if sys.platform != "win32":
        raise RuntimeError("檢查目標需要 Windows")
    import pythoncom
    pythoncom.CoInitialize()
    try:
        profile, _launch = profile_for_task(task)
        window = find_window(profile, task.get("window_name") or "")
        lines = [f"視窗：{window.window_text()}"]
        try:
            edit = find_input(window, profile)
            lines.append("輸入框：" + ", ".join(sorted(control_labels(edit)) or ["（沒有名稱）"]))
        except RuntimeError as error:
            lines.append(str(error))
            edit = None
        try:
            button = find_send(window, profile, edit)
            lines.append("送出按鈕：" + ", ".join(sorted(control_labels(button)) or ["（沒有名稱）"]))
        except RuntimeError as error:
            lines.append(str(error))
        return "\n".join(lines)
    finally:
        pythoncom.CoUninitialize()


def ensure_window(profile, launch, title, notes):
    try:
        return find_window(profile, title)
    except TargetWindowMissing:
        pass
    target = launch_target(profile, launch)
    notes.append(f"視窗未開，啟動 {target}")
    os.startfile(target)
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        time.sleep(0.3)
        try:
            return find_window(profile, title)
        except TargetWindowMissing:
            continue
    raise RuntimeError(f"{profile.label} 已啟動，但 25 秒內還沒看到視窗")


def launch_target(profile, launch):
    if apps_target(launch):
        return launch
    if launch:
        path = Path(os.path.expandvars(launch))
        if path.is_file() and path.suffix.lower() in {".exe", ".lnk"}:
            return str(path)
        raise RuntimeError(f"找不到啟動檔：{launch}")
    found = shutil.which(profile.process)
    if found:
        return found
    for root in (os.environ.get("LOCALAPPDATA"), os.environ.get("PROGRAMFILES"),
                 os.environ.get("PROGRAMFILES(X86)")):
        if not root:
            continue
        for folder in (profile.label, "Programs/" + profile.label):
            candidate = Path(root) / folder / profile.process
            if candidate.is_file():
                return str(candidate)
    import psutil
    for process in psutil.process_iter(["name"]):
        try:
            if (process.info["name"] or "").casefold() == profile.process.casefold():
                executable = process.exe()
                if executable:
                    return executable
        except (psutil.Error, OSError):
            continue
    raise RuntimeError(f"請先開啟 {profile.label}，或把捷徑拖進來")


def find_window(profile, title):
    from pywinauto import Desktop
    import psutil
    import win32gui
    wanted = (title or "").strip()
    matches = []
    for window in Desktop(backend="uia").windows(visible_only=True):
        try:
            name = psutil.Process(window.process_id()).name()
        except (psutil.Error, OSError):
            continue
        if name.casefold() != profile.process.casefold():
            continue
        if wanted and window.window_text() != wanted:
            continue
        matches.append(window)
    if not matches:
        raise TargetWindowMissing(f"找不到 {profile.label} 視窗")
    if len(matches) == 1:
        return matches[0]
    foreground = win32gui.GetForegroundWindow()
    focused = [window for window in matches if window.handle == foreground]
    if len(focused) == 1:
        return focused[0]
    titles = "、".join(window.window_text() or "（無標題）" for window in matches[:6])
    raise RuntimeError(f"找到 {len(matches)} 個 {profile.label} 視窗：{titles}。請填視窗標題。")


def focus_window(window):
    if not activate_window(getattr(window, "handle", 0)):
        raise RuntimeError("無法把目標視窗拉到最前面，未輸入文字")


def is_target_foreground(window):
    user32, _kernel32 = _win32()
    return _same_top(user32, user32.GetForegroundWindow(), getattr(window, "handle", 0))


def activate_window(hwnd):
    """Bring a top-level window forward.

    SetForegroundWindow returns access denied when this scheduler is not the
    foreground process. Retry with the foreground thread attached, a momentary
    Alt tap, and a temporary lock-timeout of zero. The timeout is restored.
    """
    user32, kernel32 = _win32()
    hwnd = _hwnd_value(hwnd)
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    root = _hwnd_value(user32.GetAncestor(hwnd, 2)) or hwnd
    if user32.IsIconic(root):
        user32.ShowWindow(root, 9)  # SW_RESTORE
    if _same_top(user32, user32.GetForegroundWindow(), root):
        return True
    user32.ShowWindow(root, 5)  # SW_SHOW
    _attached_foreground(user32, kernel32, root)
    if _wait_foreground(user32, root, 0.15):
        return True
    _alt_foreground(user32, root)
    if _wait_foreground(user32, root, 0.2):
        return True
    switch = getattr(user32, "SwitchToThisWindow", None)
    if switch is not None:
        switch(root, False)
    if _wait_foreground(user32, root, 0.15):
        return True
    _unlock_foreground_timeout(user32, root)
    if _wait_foreground(user32, root, 0.2):
        return True
    _topmost_pulse(user32, root)
    return _wait_foreground(user32, root, 0.25)


_USER32 = None
_KERNEL32 = None


def _win32():
    global _USER32, _KERNEL32
    if _USER32 is not None:
        return _USER32, _KERNEL32
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
    if hasattr(user32, "SwitchToThisWindow"):
        user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        user32.SwitchToThisWindow.restype = None
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    _USER32 = user32
    _KERNEL32 = kernel32
    return user32, kernel32


def _hwnd_value(value):
    if not value:
        return 0
    return int(value)


def _same_top(user32, left, right):
    left = _hwnd_value(left)
    right = _hwnd_value(right)
    if not left or not right:
        return False
    if left == right:
        return True
    left_root = _hwnd_value(user32.GetAncestor(left, 2)) or left
    right_root = _hwnd_value(user32.GetAncestor(right, 2)) or right
    return left_root == right_root


def _wait_foreground(user32, hwnd, seconds):
    deadline = time.monotonic() + seconds
    while True:
        if _same_top(user32, user32.GetForegroundWindow(), hwnd):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _attached_foreground(user32, kernel32, hwnd):
    current = kernel32.GetCurrentThreadId()
    foreground = user32.GetForegroundWindow()
    threads = []
    if foreground:
        threads.append(user32.GetWindowThreadProcessId(foreground, None))
    threads.append(user32.GetWindowThreadProcessId(hwnd, None))
    attached = []
    try:
        for thread in threads:
            if thread and thread != current and thread not in attached:
                if user32.AttachThreadInput(current, thread, True):
                    attached.append(thread)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        for thread in attached:
            user32.AttachThreadInput(current, thread, False)


def _alt_foreground(user32, hwnd):
    # A released Alt counts as input, which lets this thread take the foreground.
    alt = 0x12
    user32.keybd_event(alt, 0, 0, 0)
    try:
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    finally:
        user32.keybd_event(alt, 0, 0x0002, 0)


def _unlock_foreground_timeout(user32, hwnd):
    import ctypes
    from ctypes import wintypes
    reader = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.UINT, wintypes.UINT,
        ctypes.POINTER(wintypes.UINT), wintypes.UINT,
    )(("SystemParametersInfoW", user32))
    writer = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT,
    )(("SystemParametersInfoW", user32))
    previous = wintypes.UINT(0)
    if not reader(0x2000, 0, ctypes.byref(previous), 0):
        _alt_foreground(user32, hwnd)
        return
    writer(0x2001, 0, ctypes.c_void_p(0), 0)
    try:
        _alt_foreground(user32, hwnd)
    finally:
        writer(0x2001, 0, ctypes.c_void_p(previous.value), 0)


def _topmost_pulse(user32, hwnd):
    from ctypes import wintypes
    flags = 0x0001 | 0x0002 | 0x0040
    user32.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, flags)
    try:
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
    finally:
        user32.SetWindowPos(hwnd, wintypes.HWND(-2), 0, 0, 0, 0, flags)


def open_new_conversation(window, profile, notes):
    try:
        button = find_named_button(window, profile.new_chat_names)
    except RuntimeError:
        button = None
    if button is not None:
        try:
            button.iface_invoke.Invoke()
        except Exception:
            button.click_input()
        notes.append("已按新對話按鈕")
        return
    if not profile.new_chat_keys:
        raise RuntimeError("找不到新對話按鈕")
    from .profiles import keys_text
    window.type_keys(profile.new_chat_keys, pause=0.05, set_foreground=False)
    notes.append(f"已送出新對話快速鍵 {keys_text(profile.new_chat_keys)}")


def wait_input(window, profile, notes, title):
    current = window
    started = time.monotonic()
    deadline = started + 15
    last = "找不到輸入框"
    focused = False
    while True:
        try:
            return find_input(current, profile), current
        except RuntimeError as error:
            last = str(error)
        if profile.focus_keys and not focused and time.monotonic() - started >= 2:
            # Press the focus shortcut once. In Antigravity this is Ctrl+L, and it can also toggle the panel.
            focused = True
            try:
                focus_window(current)
                current.type_keys(profile.focus_keys, pause=0.05, set_foreground=False)
                notes.append("已把焦點送進訊息框")
            except Exception as error:
                notes.append(f"無法把焦點送進訊息框：{error}")
        if time.monotonic() >= deadline:
            raise RuntimeError(last)
        time.sleep(0.25)
        try:
            current = find_window(profile, title)
        except TargetWindowMissing as error:
            raise RuntimeError(str(error)) from error
        except RuntimeError:
            pass


def refuse_other_draft(profile, window, edit, prompt):
    current = control_value(edit)
    if is_placeholder(profile, current) or current == prompt:
        return
    if profile.paste_with_keyboard or not hasattr(edit, "set_edit_text"):
        try:
            find_send(window, profile, edit)
        except RuntimeError:
            return
        raise RuntimeError(f"{profile.label} 已有其他草稿，未覆蓋")
    if current.strip():
        raise RuntimeError(f"{profile.label} 已有其他草稿，未覆蓋")


def set_control_value(control, text, window, keyboard):
    try:
        window.set_focus()
    except Exception:
        pass
    if not is_target_foreground(window):
        focus_window(window)
    try:
        control.set_focus()
    except Exception:
        pass
    try:
        control.click_input()
    except Exception:
        pass
    try:
        control.set_focus()
    except Exception:
        pass
    if hasattr(control, "set_edit_text") and not keyboard:
        control.set_edit_text(text)
        return
    if not is_target_foreground(window):
        raise RuntimeError("無法確認目標視窗，未填入文字")
    previous = _read_clipboard()
    _write_clipboard(text)
    try:
        control.type_keys("^a^v", pause=0.08, set_foreground=False)
        time.sleep(0.35)
    finally:
        _restore_clipboard(previous)


def click_send(window, edit, profile):
    time.sleep(0.2)
    deadline = time.monotonic() + 5
    while True:
        try:
            find_send(window, profile, edit)
            time.sleep(0.1)
            button = find_send(window, profile, edit)
            break
        except RuntimeError as error:
            if time.monotonic() >= deadline:
                return _press_enter(edit, window, error)
            time.sleep(0.1)
    try:
        button.click_input()
    except Exception:
        button.iface_invoke.Invoke()
    return f"已點擊 {profile.label} 送出按鈕"


def _press_enter(edit, window, error):
    if not is_target_foreground(window):
        raise RuntimeError("已填入，但找不到送出按鈕") from error
    edit.set_focus()
    edit.type_keys("{ENTER}", set_foreground=False)
    return "找不到送出按鈕，已按 Enter。請在畫面上確認有送出"


def find_input(window, profile):
    matches = _named_controls(
        window, profile.input_types, profile.input_names, profile.input_ids,
        loose=profile.key == "claude" and not profile.exact_input)
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise RuntimeError(f"找到 {len(matches)} 個輸入框，請在進階填輸入框名稱")
    if profile.key == "custom" and not profile.exact_input:
        only = _single_editor(window)
        if only is not None:
            return only
    if profile.exact_input:
        raise RuntimeError("找不到符合名稱的輸入框")
    raise RuntimeError("找不到輸入框，請在進階填輸入框名稱")


def find_send(window, profile, near):
    parent = None
    if near is not None:
        try:
            parent = near.parent()
        except Exception:
            parent = None
    if parent is not None:
        try:
            return _one_button(parent, profile.send_names, "送出按鈕")
        except RuntimeError:
            pass
    return _one_button(window, profile.send_names, "送出按鈕")


def find_named_button(window, names):
    return _one_button(window, names, "新對話按鈕")


def _one_button(root, names, label):
    matches = _named_controls(root, ("Button",), names, ())
    if len(matches) != 1:
        reason = "找不到" if not matches else f"找到 {len(matches)} 個"
        raise RuntimeError(f"{reason}{label}")
    return matches[0]


def _named_controls(root, types, names, ids, loose=False):
    from .profiles import normalize_label
    found = []
    folded = {name.casefold() for name in names}
    loose_names = {normalize_label(name) for name in names} if loose else set()
    for control_type in types:
        try:
            controls = root.descendants(control_type=control_type)
        except Exception:
            continue
        for control in controls:
            if not _usable(control):
                continue
            labels = control_labels(control)
            if loose:
                hit = bool({normalize_label(label) for label in labels} & loose_names)
            else:
                hit = bool({label.casefold() for label in labels} & folded)
            try:
                automation_id = control.element_info.automation_id
            except Exception:
                automation_id = ""
            if hit or (ids and automation_id in ids):
                found.append(control)
    return found


def _single_editor(window):
    edits = []
    boxes = []
    for control_type, bucket in (("Edit", edits), ("ComboBox", boxes)):
        try:
            controls = window.descendants(control_type=control_type)
        except Exception:
            continue
        for control in controls:
            if _usable(control):
                bucket.append(control)
    if len(edits) == 1:
        return edits[0]
    if not edits and len(boxes) == 1:
        return boxes[0]
    return None


def _usable(control):
    try:
        return bool(control.is_visible() and control.is_enabled())
    except Exception:
        return False


def control_labels(control):
    labels = set()
    try:
        name = control.element_info.name
    except Exception:
        name = None
    if isinstance(name, str) and name.strip():
        labels.add(name.strip())
    try:
        text = control.window_text()
    except Exception:
        text = None
    if isinstance(text, str) and text.strip():
        labels.add(text.strip())
    return labels


def control_value(control):
    if hasattr(control, "get_value"):
        try:
            return control.get_value()
        except Exception:
            pass
    try:
        return control.iface_value.CurrentValue or ""
    except Exception:
        return ""


def _read_clipboard():
    import win32clipboard
    try:
        win32clipboard.OpenClipboard()
        try:
            return win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        return None


def _write_clipboard(text):
    import win32clipboard
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
    finally:
        win32clipboard.CloseClipboard()


def _restore_clipboard(previous):
    if previous is None:
        return
    try:
        _write_clipboard(previous)
    except Exception:
        pass
