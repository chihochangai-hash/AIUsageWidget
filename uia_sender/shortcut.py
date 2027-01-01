"""Turn a dropped shortcut into a launch target without starting it."""
from pathlib import Path
import hashlib
import struct
import sys

APPS_PREFIX = "shell:AppsFolder\\"
APPS_CLSID_PREFIX = "::{4234d49b-0245-4df3-b780-3893943456e1}\\"
SHELL_LINK = bytes.fromhex("4c0000000114020000000000c000000000000046")


def apps_target(value):
    if not isinstance(value, str):
        return None
    for prefix in (APPS_PREFIX, APPS_CLSID_PREFIX):
        if value.lower().startswith(prefix.lower()):
            identity = value[len(prefix):]
            if identity and len(identity) <= 256 and not any(
                    ord(char) < 32 or char in '\\/:"<>|?*' for char in identity):
                return APPS_PREFIX + identity
    return None


def looks_like_target(path):
    try:
        file = Path(path)
    except (TypeError, ValueError):
        return False
    return file.is_absolute() and file.suffix.lower() in {".exe", ".lnk"}


def accept_local_path(path):
    if not looks_like_target(path):
        return None
    file = Path(path)
    try:
        if file.is_file():
            return str(file)
    except OSError:
        return None
    return None


def accept_dropped_text(text):
    if not isinstance(text, str):
        return None
    cleaned = text.strip().strip('"')
    if not cleaned or "\n" in cleaned or "\r" in cleaned:
        return None
    target = apps_target(cleaned)
    if target:
        return target
    return accept_local_path(cleaned)


def absolute_pidl(data):
    """Validate a single-item CIDA and concatenate parent and child PIDLs."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 12 or len(data) > 1024 * 1024:
        return None
    count, parent, child = struct.unpack_from("<III", data)
    if count != 1:
        return None

    def read(offset):
        if offset < 12 or offset >= len(data):
            raise ValueError("Invalid PIDL offset")
        start = offset
        while offset + 2 <= len(data):
            size = struct.unpack_from("<H", data, offset)[0]
            if size == 0:
                return data[start:offset], (start, offset + 2)
            if size < 2 or offset + size > len(data):
                break
            offset += size
        raise ValueError("Truncated PIDL")

    try:
        parent_data, parent_range = read(parent)
        child_data, child_range = read(child)
        if max(parent_range[0], child_range[0]) < min(parent_range[1], child_range[1]):
            return None
        if not child_data:
            return None
        return parent_data + child_data + b"\0\0"
    except ValueError:
        return None


def parsing_name(pidl):
    if sys.platform != "win32" or not pidl:
        return None
    import ctypes
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole = ctypes.OleDLL("ole32")
    get_name = shell.SHGetNameFromIDList
    get_name.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)]
    get_name.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    buffer = ctypes.create_string_buffer(pidl)
    result = ctypes.c_void_p()
    apps_folder = ctypes.c_void_p()
    try:
        if get_name(buffer, 0x80028000, ctypes.byref(result)) < 0 or not result.value:
            return None
        name = ctypes.wstring_at(result)
        parse = shell.SHParseDisplayName
        parse.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p,
                          ctypes.POINTER(ctypes.c_void_p), ctypes.c_uint, ctypes.c_void_p]
        parse.restype = ctypes.c_long
        is_parent = shell.ILIsParent
        is_parent.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int]
        is_parent.restype = ctypes.c_int
        if (parse("shell:AppsFolder", None, ctypes.byref(apps_folder), 0, None) >= 0
                and apps_folder.value and is_parent(apps_folder, buffer, True)):
            return apps_target(name) or apps_target(APPS_PREFIX + name)
        return name
    finally:
        if result.value:
            ole.CoTaskMemFree(result)
        if apps_folder.value:
            ole.CoTaskMemFree(apps_folder)


def shell_drop_target(data):
    pidl = absolute_pidl(data)
    if not pidl:
        return None
    name = parsing_name(pidl)
    if not name:
        return None
    target = apps_target(name)
    if target:
        return target
    return accept_local_path(name)


def virtual_shortcut_name(descriptor):
    if not isinstance(descriptor, (bytes, bytearray)):
        return None
    if len(descriptor) < 596 or int.from_bytes(descriptor[:4], "little") != 1:
        return None
    try:
        name = bytes(descriptor[76:596]).decode("utf-16-le").split("\0", 1)[0]
    except UnicodeError:
        return None
    if not name.lower().endswith(".lnk"):
        return None
    return name


def save_virtual_shortcut(contents, directory):
    if not isinstance(contents, (bytes, bytearray)):
        return None
    data = bytes(contents)
    if not 76 <= len(data) <= 1024 * 1024 or not data.startswith(SHELL_LINK):
        return None
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (hashlib.sha256(data).hexdigest() + ".lnk")
    if not path.exists():
        with path.open("xb") as output:
            output.write(data)
    return str(path)


def resolve_exe_name(path):
    """Read a shortcut target. This does not launch the shortcut."""
    if not path or not isinstance(path, str):
        return None
    if apps_target(path):
        return None
    file = Path(path)
    suffix = file.suffix.lower()
    if suffix == ".exe":
        return file.name
    if suffix != ".lnk" or sys.platform != "win32":
        return None
    try:
        import win32com.client
        shortcut = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(file))
        target = str(shortcut.TargetPath or "")
    except Exception:
        return None
    if target.lower().endswith(".exe"):
        return Path(target).name
    return None
