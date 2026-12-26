"""Window commands Jarvis does itself: minimize, maximize, switch, show the desktop, open an app.

No model and no picture of the screen are needed, and nothing here toggles, so
doing a step twice changes nothing."""

import ctypes
import os
import re
from ctypes import wintypes

import voice

user32 = ctypes.WinDLL("user32")
dwmapi = ctypes.WinDLL("dwmapi")
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

POLITE = r"(?:(?:please|can you|could you|would you|just|now)\s+)*"
DESKTOP = re.compile(
    POLITE + r"(?:show|open|open up|display|go to|go back to|take me to|bring up|see)\s+(?:me\s+)?(?:to\s+)?"
    r"(?:the\s+|my\s+)?(?:desktop|home screen)(?:\s+screen)?(?:\s+please)?", re.I)
ALL = re.compile(
    POLITE + r"minimi[sz]e\s+(?:all|everything|all\s+(?:of\s+)?(?:the\s+|my\s+)?(?:windows?|apps?|applications?|tabs|screens?))"
    r"(?:\s+please)?", re.I)
WINDOW = re.compile(
    POLITE + r"(minimi[sz]e|maximi[sz]e|switch\s+to|bring\s+up|go\s+to|show\s+me)\s+(?:the\s+|my\s+)?(.+?)"
    r"(?:\s+(?:window|app|application|screen))?(?:\s+please)?", re.I)
THING = r"(?:\s+(?:the|this|that|my))?\s+(?:video|song|music|movie|audio|track|playback|it)"
MEDIA = [(re.compile(POLITE + pattern + r"(?:\s+(?:for me|please|now))*", re.I), action) for pattern, action in (
    (r"(?:pause|paused|stop playing)(?:" + THING + r")+", "pause"),
    (r"(?:resume|unpause|continue|play)(?:(?:\s+(?:the|this))?\s+(?:video|song|music|movie))(?:\s+again)?", "resume"),
    (r"(?:play\s+(?:the\s+)?|skip\s+to\s+(?:the\s+)?|go\s+to\s+(?:the\s+)?)?next\s+(?:song|video|track)|skip\s+(?:this|the)\s+(?:song|video|track)", "next"),
    (r"(?:unmute)(?:\s+(?:the\s+)?(?:sound|volume|audio|it|laptop|computer))?", "unmute"),
    (r"(?:mute)(?:\s+(?:the\s+)?(?:sound|volume|audio|it|laptop|computer))?", "mute"),
    (r"(?:increase|raise|turn\s+up)\s+(?:the\s+)?volume|(?:turn\s+(?:the\s+)?)?volume\s+up|(?:make\s+it\s+)?louder", "louder"),
    (r"(?:decrease|reduce|lower|turn\s+down)\s+(?:the\s+)?volume|(?:turn\s+(?:the\s+)?)?volume\s+down|(?:make\s+it\s+)?quieter", "quieter"),
)]
LEVEL = re.compile(POLITE + r"(?:(?:set|put|turn|increase|decrease|reduce|raise|lower)\s+)?(?:up\s+|down\s+)?(?:the\s+)?volume\s+(?:up\s+|down\s+)?(?:to|at)\s+"
                   r"(\d{1,3})\s*(?:%|percent)?(?:\s+please)?", re.I)
MEDIA_SAYS = {"pause": "pausing it", "resume": "playing it", "next": "skipping to the next one", "mute": "muting the sound",
              "unmute": "turning the sound back on", "louder": "turning the volume up", "quieter": "turning the volume down"}
THIS = {"this", "it", "that", "window", "this window", "current window", "this app"}
COURTESY = {"please", "thanks", "thank you", "now", "ok", "okay", "for me"}
# What speech recognition writes for app names it does not know. Used only when nothing is really called that.
MISHEARD = {"cloud": "claude", "clouds": "claude", "claud": "claude", "clod": "claude", "clawed": "claude", "clause": "claude"}


def open_windows() -> list[tuple[int, str, str]]:
    """(handle, title, program name) of the windows a person would call open."""
    import psutil

    found = []

    def each(hwnd, _):
        length = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
        if not length or not user32.IsWindowVisible(wintypes.HWND(hwnd)) or user32.GetWindowLongW(hwnd, -20) & 0x80:
            return True
        hidden = ctypes.c_int()
        dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(hidden), 4)
        if hidden.value:
            return True
        title, pid = ctypes.create_unicode_buffer(length + 1), wintypes.DWORD()
        user32.GetWindowTextW(wintypes.HWND(hwnd), title, length + 1)
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if pid.value == os.getpid() and title.value.startswith("Jarvis "):
            return True
        try:
            program = psutil.Process(pid.value).name().removesuffix(".exe")
        except psutil.Error:
            program = ""
        found.append((hwnd, title.value, program))
        return True

    user32.EnumWindows(ENUM(each), 0)
    return [w for w in found if w[1] != "Program Manager"]


def windows_called(name: str, windows) -> list[tuple[int, str, str]]:
    asked = voice.words_of(name)
    for words in (asked, [MISHEARD.get(w, w) for w in asked]):
        if not words:
            return []
        together = "".join(words)
        # The program's own name first, then the app name that ends a title, then any title.
        for fits in (lambda w: together == "".join(voice.words_of(w[2])),
                     lambda w: set(words) <= set(voice.words_of(re.split(r"\s[-\u2013\u2014|]\s", w[1])[-1])),
                     lambda w: set(words) <= set(voice.words_of(w[1]))):
            if found := [w for w in windows if fits(w)]:
                return found
    return []


def steps_of(text: str, apps, windows=None) -> list[tuple[str, str, object]] | None:
    """The steps (kind, name, target) when Jarvis can do all of `text` itself, else None."""
    parts = [p for p in re.split(r"\s*(?:[,.;!?]+|\band\s+then\b|\bthen\b|\band\b)\s*", text.strip(), flags=re.I)
             if p and p.lower() not in COURTESY]
    if not parts or len(parts) > 5:
        return None
    steps = []
    for part in parts:
        if DESKTOP.fullmatch(part) or ALL.fullmatch(part):
            steps.append(("desktop", "the desktop", None))
        elif media := next((action for pattern, action in MEDIA if pattern.fullmatch(part)), None):
            steps.append(("media", MEDIA_SAYS[media], media))
        elif level := LEVEL.fullmatch(part):
            steps.append(("media", f"setting the volume to {min(100, int(level.group(1)))} percent", min(100, int(level.group(1)))))
        elif app := app_called(part, apps):
            steps.append(("open", *app))
        elif match := WINDOW.fullmatch(part):
            verb, name = match.group(1).lower(), match.group(2)
            kind = "minimize" if verb.startswith("mini") else "maximize" if verb.startswith("maxi") else "switch"
            if windows is None:
                windows = open_windows()
            if name.lower() in THIS and kind != "switch":
                front = user32.GetForegroundWindow()
                found = [w for w in windows if w[0] == front]
            else:
                found = windows_called(name, windows)
            if not found:
                return None
            label = found[0][2] if len(found[0][2]) > 2 else found[0][1]
            steps.append((kind, label[:1].upper() + label[1:], [w[0] for w in found]))
        else:
            return None
    return steps


def app_called(part: str, apps):
    part = re.sub(r"\b(open|launch|start)\s+(?:up\s+)?me\b", r"\1", part, flags=re.I)
    if app := voice.app_to_open(part, apps):
        return app
    fixed = " ".join(MISHEARD.get(w.lower(), w) for w in part.split())
    return voice.app_to_open(fixed, apps) if fixed != part else None


SAYS = {"desktop": "showing the desktop", "open": "opening {}", "minimize": "minimizing {}", "maximize": "maximizing {}",
        "switch": "switching to {}", "media": "{}"}


def describe(steps) -> str:
    said = [SAYS[kind].format(name) for kind, name, _ in steps]
    text = said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]
    return text[0].upper() + text[1:]


def media(action) -> str:
    """Play, pause, volume. Returns what to tell instead, when there was nothing to do."""
    import sound

    if isinstance(action, int):
        sound.volume(action)
    elif action in ("louder", "quieter"):
        sound.volume(change=15 if action == "louder" else -15)
    elif action in ("mute", "unmute"):
        sound.volume(mute=action == "mute")
    elif action == "next":
        sound.key(sound.NEXT)
    elif sound.playing() == (action == "pause"):  # one key does both, so look first which one it would be
        sound.key(sound.PLAY_PAUSE)
    else:
        return "Nothing is playing right now" if action == "pause" else "It is already playing"
    return ""


def do(steps) -> str:
    note = ""
    for kind, _, target in steps:
        if kind == "media":
            note = media(target) or note
            continue
        if kind == "desktop":
            import win32com.client

            win32com.client.Dispatch("Shell.Application").MinimizeAll()  # not a toggle, unlike Win+D
        elif kind == "open":
            voice.open_app(target)
        elif kind == "minimize":
            for hwnd in target:
                user32.ShowWindowAsync(wintypes.HWND(hwnd), 6)
        else:
            hwnd = wintypes.HWND(target[0])
            if kind == "maximize":
                user32.ShowWindowAsync(hwnd, 3)
            elif user32.IsIconic(hwnd):
                user32.ShowWindowAsync(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
    return note
