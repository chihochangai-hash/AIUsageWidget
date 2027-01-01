"""Desktop agent selectors used to fill a chat and press send.

The names follow the Windows UI Automation candidates in the AI Remote host:
ChatGPT and Claude expose an Edit composer; Antigravity exposes a ComboBox.
"""
from dataclasses import dataclass, replace
from pathlib import Path
import unicodedata


SEND_NAMES = (
    "send", "send prompt", "send message", "submit",
    "傳送", "傳送訊息", "送出", "发送", "发送消息",
)
NEW_CHAT_NAMES = (
    "new chat", "new conversation", "start new chat",
    "新對話", "新聊天", "新的對話", "開啟新對話",
)


@dataclass(frozen=True)
class AgentProfile:
    key: str
    label: str
    process: str
    input_names: tuple
    input_ids: tuple = ()
    input_types: tuple = ("Edit",)
    send_names: tuple = SEND_NAMES
    new_chat_names: tuple = NEW_CHAT_NAMES
    # pywinauto type_keys. Ctrl+N is unsafe in Antigravity: the editor treats it as a new file.
    new_chat_keys: str = "^+o"
    paste_with_keyboard: bool = False
    focus_keys: str = ""
    exact_input: bool = False
    exact_send: bool = False


CHATGPT = AgentProfile(
    "chatgpt", "ChatGPT", "chatgpt.exe",
    ("ask anything", "message chatgpt", "向 ChatGPT 傳送訊息", "詢問任何問題",
     "提出任何問題", "想做什麼都可以", "與 Codex 協作"),
    ("prompt-textarea",),
    new_chat_keys="^+o",
    paste_with_keyboard=True,
)
CLAUDE = AgentProfile(
    "claude", "Claude", "claude.exe",
    ("reply to claude...", "reply to claude", "message claude", "向 Claude 傳送訊息",
     "write your prompt to claude", "reply", "reply...", "回覆",
     "今天我能為您做些什麼？", "今天我能為您做些什麼?",
     "撰寫您要傳送給 Claude 的提示"),
    new_chat_keys="^+o",
)
ANTIGRAVITY = AgentProfile(
    "antigravity", "Antigravity", "antigravity.exe",
    ("message input", "ask anything", "ask anything...", "message agent"),
    input_types=("ComboBox",),
    # Ctrl+Shift+L starts a conversation. Ctrl+N on the editor creates a file.
    new_chat_keys="^+l",
    paste_with_keyboard=True,
    focus_keys="^l",
)

CURSOR = AgentProfile(
    "cursor", "Cursor", "cursor.exe",
    ("plan, search, build anything", "ask anything", "message", "chat", "prompt", "輸入"),
    input_types=("Edit", "ComboBox"),
    new_chat_keys="^+l",
    paste_with_keyboard=True,
    focus_keys="^l",
)

PROFILES = {item.key: item for item in (CHATGPT, CLAUDE, ANTIGRAVITY, CURSOR)}
AGENT_CHOICES = (
    ("chatgpt", "ChatGPT"),
    ("claude", "Claude"),
    ("antigravity", "Antigravity"),
    ("cursor", "Cursor"),
    ("custom", "自訂"),
)


def profile_for_process(exe_name):
    if not exe_name:
        return None
    folded = Path(exe_name).name.casefold()
    for profile in PROFILES.values():
        if profile.process.casefold() == folded:
            return profile
    return None


def generic_profile(exe_name, new_chat_keys="^n"):
    path = Path(exe_name)
    return AgentProfile(
        "custom", path.stem or path.name, path.name,
        ("message input", "ask anything", "ask anything...", "message agent",
         "prompt", "message", "輸入", "訊息"),
        input_types=("Edit", "ComboBox"),
        new_chat_keys=new_chat_keys or "",
        paste_with_keyboard=True,
    )


def resolve_profile(agent, exe_name="", new_chat_keys=""):
    """Selected agent wins. A shortcut of a different known app is refused by the caller."""
    if agent in PROFILES:
        return PROFILES[agent]
    if not exe_name:
        raise ValueError("自訂目標請拖入 .exe 或 .lnk")
    return generic_profile(exe_name, new_chat_keys)


def with_overrides(profile, input_name="", send_name=""):
    changes = {}
    if input_name:
        changes["input_names"] = (input_name,)
        changes["input_ids"] = ()
        changes["exact_input"] = True
    if send_name:
        changes["send_names"] = (send_name,)
        changes["exact_send"] = True
    if not changes:
        return profile
    return replace(profile, **changes)


def normalize_label(value):
    normalized = unicodedata.normalize("NFKC", value or "").casefold()
    return "".join(
        char for char in normalized
        if not char.isspace() and not unicodedata.category(char).startswith("P")
    )


def is_placeholder(profile, value):
    if not isinstance(value, str) or not value.strip():
        return True
    if profile.key == "claude":
        return normalize_label(value) in {normalize_label(name) for name in profile.input_names}
    if profile.key == "chatgpt":
        folded = value.replace("\r", "").strip().casefold()
        return folded in {name.casefold() for name in profile.input_names}
    return False


def keys_text(keys):
    if keys == "^+o":
        return "Ctrl+Shift+O"
    if keys == "^+l":
        return "Ctrl+Shift+L"
    if keys == "^n":
        return "Ctrl+N"
    if not keys:
        return "只按新對話按鈕"
    return keys
