"""Settings, keys, model lists, shortcuts and log reading for the Jarvis window."""

import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
SETTINGS_FILE = HERE / "settings.json"
RUNS_DIR = HERE / "runs"
PYTHON = Path(sys.executable).with_name("python.exe")

# name shown: (vendor, environment variable of its key, suggested models, who gets the screen)
SERVICES = {
    "ChatGPT plan (no key)": ("chatgpt", None, [], "OpenAI"),
    "OpenAI API": ("openai", "OPENAI_API_KEY", ["gpt-6-luna"], "OpenAI"),
    "Anthropic (Claude)": (
        "anthropic", "ANTHROPIC_API_KEY", ["claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6"], "Anthropic"),
    "Google Gemini": ("gemini", "GEMINI_API_KEY", ["gemini-3.1-flash-lite"], "Google"),
    "OpenRouter": (
        "openrouter", "OPENROUTER_API_KEY", ["anthropic/claude-haiku-5.5", "google/gemini-3.1-flash-lite"],
        "OpenRouter and the model's company"),
    "Ollama (this PC)": ("ollama", None, [], None),
    "Offline demo (preview only)": ("fake", None, ["demo"], None),
}
VENDOR_NAMES = {v[0]: k for k, v in SERVICES.items()}

MODES = {"preview": "Preview", "ask": "Ask first", "never": "Never ask"}
EXPLAIN = {"minimal": "Minimal: only questions, answers and problems", "medium": "Medium: what it did, in a sentence",
           "full": "Everything: each step, and why"}
SPEECH = {
    "parakeet:v3": "Parakeet v3, advanced (about 670 MB)",
    "whisper:turbo": "Whisper turbo, advanced, most languages (about 1.1 GB)",
    "whisper:small": "Whisper small, basic (about 250 MB)",
}
LANGUAGES = {
    "auto": "Detect automatically", "en": "English", "hi": "Hindi", "te": "Telugu", "ta": "Tamil", "es": "Spanish",
    "fr": "French", "de": "German", "ar": "Arabic", "zh": "Chinese", "ja": "Japanese",
}
VOICES = {
    "bm_george": "George, calm British", "bm_lewis": "Lewis, deep British", "am_michael": "Michael, calm American",
    "am_fenrir": "Fenrir, warm American",
}
DEFAULTS = {
    "name": "Jarvis", "provider": "chatgpt:gpt-6-luna", "mode": "ask", "speech": "parakeet:v3", "language": "auto",
    "speak": True, "only_me": True, "address": "sir", "explain": "medium", "voice": "bm_george",
}


# ---------------------------------------------------------------- settings, keys
def load_settings() -> dict:
    settings = dict(DEFAULTS)
    try:
        saved = json.loads(SETTINGS_FILE.read_text("utf-8"))
        settings.update({k: v for k, v in saved.items() if k in DEFAULTS and isinstance(v, type(DEFAULTS[k]))})
    except (OSError, ValueError, AttributeError):
        pass
    if settings["mode"] not in MODES:
        settings["mode"] = DEFAULTS["mode"]
    if settings["voice"] not in VOICES:
        settings["voice"] = DEFAULTS["voice"]
    if settings["speech"] not in SPEECH:
        settings["speech"] = DEFAULTS["speech"]
    if settings["provider"].partition(":")[0] not in VENDOR_NAMES:
        settings["provider"] = DEFAULTS["provider"]
    settings["name"] = settings["name"].strip() or DEFAULTS["name"]
    return settings


def save_settings(settings: dict) -> None:
    part = SETTINGS_FILE.with_suffix(".tmp")
    part.write_text(json.dumps(settings, indent=2), "utf-8")
    os.replace(part, SETTINGS_FILE)


def _credential(vendor: str, app: str = "Jarvis") -> str:
    return f"{app}/{vendor}"


def read_key(vendor: str) -> str | None:
    """Keys are kept in Windows Credential Manager, never in a file."""
    import win32cred

    for app in ("Jarvis", "Freefall"):  # keys saved before the app was renamed still count
        try:
            blob = win32cred.CredRead(_credential(vendor, app), win32cred.CRED_TYPE_GENERIC)["CredentialBlob"]
            if blob:
                return blob.decode("utf-16-le")
        except Exception:
            pass
    return None


def write_key(vendor: str, key: str) -> None:
    import win32cred

    win32cred.CredWrite({
        "Type": win32cred.CRED_TYPE_GENERIC, "TargetName": _credential(vendor), "UserName": "Jarvis",
        "CredentialBlob": key, "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE,
    }, 0)


def delete_key(vendor: str) -> None:
    import win32cred

    for app in ("Jarvis", "Freefall"):
        try:
            win32cred.CredDelete(_credential(vendor, app), win32cred.CRED_TYPE_GENERIC, 0)
        except Exception:
            pass


# ---------------------------------------------------------------- model lists
def chatgpt_models() -> list[str]:
    try:
        cache = json.loads((Path.home() / ".codex" / "models_cache.json").read_text("utf-8"))
        return [m["slug"] for m in cache["models"]
                if m.get("visibility") == "list" and "image" in m.get("input_modalities", ["image"])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _ollama(path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body else None
    with urllib.request.urlopen("http://localhost:11434" + path, data, timeout=4) as reply:
        return json.load(reply)


def list_models(vendor: str) -> tuple[list[str], str]:
    """(models, a note for the user). May use the network: call off the UI thread."""
    if vendor == "chatgpt":
        models = chatgpt_models()
        return models, "Models your ChatGPT plan lists." if models else "No list found. Is the Codex app signed in?"
    if vendor == "ollama":
        try:
            names = [m["name"] for m in _ollama("/api/tags")["models"]]
            seeing = [n for n in names if "vision" in _ollama("/api/show", {"model": n}).get("capabilities", [])]
        except Exception:
            return [], "Ollama is not answering on this PC."
        if seeing:
            return seeing, "Installed Ollama models that can read the screen."
        return [], "None of your Ollama models can read images, so they cannot see the screen."
    if vendor == "openrouter":
        try:
            done = subprocess.run(
                [str(PYTHON), "-m", "freefall", "models", "--provider", "openrouter", "--vision", "--tools", "--json"],
                capture_output=True, text=True, encoding="utf-8", timeout=40, creationflags=subprocess.CREATE_NO_WINDOW)
            found = json.loads(done.stdout)
            rows = found["models"] if isinstance(found, dict) else found
            return [row["id"] for row in rows], f"{len(rows)} OpenRouter models that can see your screen."
        except Exception:
            return [], "Could not load the OpenRouter list. You can type a model name."
    return [], "Pick a suggestion or type any model name this service offers."


# ---------------------------------------------------------------- global hotkeys
class Hotkeys(threading.Thread):
    """Windows-wide shortcuts. `keys`: {virtual key: name}, all with Ctrl+Shift."""

    def __init__(self, keys: dict[int, str], pressed):
        super().__init__(daemon=True)
        self.keys, self.pressed = keys, pressed
        self.failed: list[str] = []
        self.ready = threading.Event()
        self.thread_id = 0
        self.start()
        self.ready.wait(2)

    def run(self) -> None:
        user32 = ctypes.windll.user32
        self.thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        for vk, name in self.keys.items():
            if not user32.RegisterHotKey(None, vk, 0x0002 | 0x0004 | 0x4000, vk):  # Ctrl, Shift, no repeat
                self.failed.append(name)
        message = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # creates the queue stop() posts to
        self.ready.set()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == 0x0312 and message.wParam in self.keys:
                self.pressed(self.keys[message.wParam])
        for vk in self.keys:
            user32.UnregisterHotKey(None, vk)

    def stop(self) -> None:
        ctypes.windll.user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)  # WM_QUIT
        self.join(1)


# ---------------------------------------------------------------- what the log says
LINE = re.compile(r"^\[\s*[\d.]+\]\s?(.*)$")


def friendly(line: str, live: bool) -> tuple[str, str] | None:
    """(text, tag) for the activity list, or None for a line only Details shows."""
    match = LINE.match(line)
    text = (match.group(1) if match else line).strip()
    if m := re.match(r"cmd [\d.]+\s+(.*)", text):
        step = m.group(1)
        if step.startswith(("done ", "say ")):
            return None
        return ("•  " if live else "•  would ") + step, "step"
    if text.startswith("say: "):
        return None  # comes in full as @@SAY
    if text.startswith("result: "):
        body = text[8:]
        status = body.split(" ", 1)[0]
        summary = body.partition("command(s)")[2].strip(": ") or body
        if status in ("done", "unverified"):
            return (summary if live else f"Preview only, nothing was touched. {summary}"), "good"
        return f"Ended ({status}): {summary}", "bad"
    if text.startswith("provider error"):
        return None  # the result line repeats it
    if text.startswith(("DENIED", "KILL SWITCH", "refusing", "error:", "warning:", "capture unavailable")):
        return text, "bad"
    if text.startswith("turn "):
        return "Looking at the screen…", "muted"
    return None
