"""Jarvis: a voice assistant window for Windows. Tasks run on the Freefall engine."""

import ctypes
import json
import math
import os
import queue
import random
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path
from tkinter import messagebox

sys.path.insert(0, str(Path(__file__).resolve().parent))

import customtkinter as ctk

import desktop
import guess
import hearing
import router
import steps as phases
import voice
from parts import (EXPLAIN, HERE, LANGUAGES, MODES, PYTHON, RUNS_DIR, SERVICES, SPEECH, VENDOR_NAMES, VOICES, Hotkeys,
                   delete_key, friendly, list_models, load_settings, read_key, save_settings, write_key)
from speaker import Speaker
from system import Health
from training import TrainingWindow

BG, PANEL, RAISED, LINE = "#0a0a0a", "#131313", "#1e1e1e", "#2b2b2b"
INK, SOFT, MUTED = "#ffffff", "#c9c9c9", "#858585"
GREEN, BLUE, AMBER, RED = "#1fa463", "#2f8bff", "#f0b248", "#e5484d"
FONT, BOLD, ICONS = "Segoe UI", "Segoe UI Semibold", "Segoe Fluent Icons"
I_PIN, I_UNPIN, I_SETTINGS, I_LOG, I_MIC, I_SEND, I_STOP, I_HOLD, I_RESUME, I_END, I_CALL, I_CLOSE = (
    "\ue718", "\ue77a", "\ue713", "\ue9d9", "\ue720", "\ue724", "\ue71a", "\ue769", "\ue768", "\ue778", "\ue717", "\ue711")
ANSWER_SECONDS = 60
GUESS = "Did you mean this?"
CALL_IDLE_S = 120.0  # a call nobody speaks in ends by itself

user32, shell32 = ctypes.WinDLL("user32"), ctypes.WinDLL("shell32")
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.CallWindowProcW.argtypes = [ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.CallWindowProcW.restype = ctypes.c_ssize_t
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]


class AppBar(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]


shell32.SHAppBarMessage.argtypes = [wintypes.DWORD, ctypes.POINTER(AppBar)]


def work_area() -> tuple[int, int, int, int]:
    """Left, top, right, bottom of the main screen without the taskbar and sidebar, in real pixels."""
    area = wintypes.RECT()
    user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(area), 0)
    return area.left, area.top, area.right, area.bottom


def screen_size() -> tuple[int, int]:
    return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def top_window(widget) -> int:
    return user32.GetAncestor(widget.winfo_id(), 2)


def wait_keys_up(seconds: float = 3.0) -> None:
    """Until Ctrl, Shift, Y and N are released, so they do not mix with Jarvis's own keys."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x59, 0x4E)):
        time.sleep(0.02)


def blend(a: str, b: str, part: float) -> str:
    part = max(0.0, min(1.0, part))
    pairs = zip((a[1:3], a[3:5], a[5:7]), (b[1:3], b[3:5], b[5:7]))
    return "#" + "".join(f"{round(int(x, 16) + (int(y, 16) - int(x, 16)) * part):02x}" for x, y in pairs)


class RoundButton(ctk.CTkButton):
    """A true circle: the normal button keeps its corner radius free on both sides of the text."""

    def _create_grid(self) -> None:
        super()._create_grid()
        self.grid_columnconfigure((0, 4), minsize=0)


def icon_button(parent, icon: str, command, size: int = 36, color: str = "transparent", hover: str = RAISED,
                ink: str = SOFT) -> ctk.CTkButton:
    return RoundButton(parent, text=icon, width=size, height=size, corner_radius=size // 2, font=(ICONS, size * 0.42),
                         fg_color=color, hover_color=hover, text_color=ink, border_spacing=0, command=command)


class Tip:
    """The name of an icon button, shown while the mouse rests on it."""

    def __init__(self, widget, text: str):
        self.widget, self.text, self.window, self.wait = widget, text, None, None
        widget.bind("<Enter>", lambda _: self._later(), add="+")
        widget.bind("<Leave>", lambda _: self._hide(), add="+")
        widget.bind("<Button-1>", lambda _: self._hide(), add="+")

    def _later(self) -> None:
        self._hide()
        self.wait = self.widget.after(500, self._show)

    def _show(self) -> None:
        self.wait = None
        self.window = tk.Toplevel(self.widget)
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        tk.Label(self.window, text=self.text, bg=RAISED, fg=INK, font=(FONT, 9), padx=8, pady=4).pack()
        self.window.geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 6}")

    def _hide(self) -> None:
        if self.wait:
            self.widget.after_cancel(self.wait)
            self.wait = None
        if self.window:
            self.window.destroy()
            self.window = None


# ---------------------------------------------------------------- windows above the others
class Floating(tk.Toplevel):
    """A small window above the others that never takes the keyboard, not even
    when clicked (so an open Start menu stays open), and that screenshots leave out."""

    def __init__(self, app, color: str = PANEL, border: str = LINE):
        super().__init__(app)
        self.withdraw()
        self.title("Jarvis pop-up")  # not the main window's title, which a second start looks for
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=border)
        self.body = ctk.CTkFrame(self, fg_color=color, corner_radius=0)
        self.body.pack(fill="both", expand=True, padx=1, pady=1)
        self.update_idletasks()
        self.hwnd = top_window(self)
        style = user32.GetWindowLongPtrW(self.hwnd, -20)
        user32.SetWindowLongPtrW(self.hwnd, -20, style | 0x08000000 | 0x80)  # NOACTIVATE, TOOLWINDOW
        previous = user32.GetWindowLongPtrW(self.hwnd, -4)

        def handle(hwnd, message, wparam, lparam):
            if message == 0x0021:  # WM_MOUSEACTIVATE
                return 3  # MA_NOACTIVATE: take the click, leave the focus where it is
            return user32.CallWindowProcW(previous, hwnd, message, wparam, lparam)

        self._handle = WNDPROC(handle)  # kept alive with the window
        user32.SetWindowLongPtrW(self.hwnd, -4, ctypes.cast(self._handle, ctypes.c_void_p).value)
        ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(
            wintypes.HWND(self.hwnd), 33, ctypes.byref(ctypes.c_int(2)), 4)  # rounded corners

    def clear(self) -> None:
        for child in self.body.winfo_children():
            child.destroy()

    def place_at(self, where: str) -> None:
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        left, top, right, bottom = work_area()
        if where != "corner":
            left, right = 0, screen_size()[0]
        middle = left + (right - left - w) // 2
        x, y = {"middle": (middle, top + (bottom - top - h) // 2), "top": (middle, top + 24),
                "corner": (right - w - 24, bottom - h - 24)}[where]
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.deiconify()
        self.on_top()
        user32.SetWindowDisplayAffinity(self.hwnd, 0x11)

    def on_top(self) -> None:
        user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0040)


class Border:
    """The thin blue light around the whole screen while Jarvis works. Clicks go through it."""

    THICK = 5

    def __init__(self, app):
        self.sides, self.shown, self.glow, self.alpha = [], False, 0.0, 0.0
        for _ in range(4):
            window = tk.Toplevel(app)
            window.withdraw()
            window.title("Jarvis border")
            window.overrideredirect(True)
            window.attributes("-topmost", True, "-alpha", 0.0)
            canvas = tk.Canvas(window, bg=BLUE, highlightthickness=0)
            canvas.pack(fill="both", expand=True)
            sparks = [canvas.create_rectangle(0, 0, 0, 0, outline="", fill=c)
                      for c in (blend(BLUE, INK, 0.25), blend(BLUE, INK, 0.5), blend(BLUE, INK, 0.85))]
            window.update_idletasks()
            hwnd = top_window(window)
            style = user32.GetWindowLongPtrW(hwnd, -20)
            user32.SetWindowLongPtrW(hwnd, -20, style | 0x08000000 | 0x80 | 0x80000 | 0x20)  # + LAYERED, TRANSPARENT
            self.sides.append((window, canvas, sparks, hwnd))

    def draw(self, working: bool, now: float) -> None:
        self.glow = min(1.0, self.glow + 0.12) if working else max(0.0, self.glow - 0.08)
        if self.glow and not self.shown:
            w, h = screen_size()
            t = self.THICK
            for (window, *_, hwnd), (x, y, ww, hh) in zip(
                    self.sides, ((0, 0, w, t), (w - t, 0, t, h), (0, h - t, w, t), (0, 0, t, h))):
                window.geometry(f"{ww}x{hh}+{x}+{y}")
                window.deiconify()
                user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)
                user32.SetWindowDisplayAffinity(hwnd, 0x11)
            self.shown = True
        elif not self.glow and self.shown:
            for window, *_ in self.sides:
                window.withdraw()
            self.shown = False
        if not self.shown:
            return
        w, h = screen_size()
        around = 2 * (w + h)
        head = now * around / 5 % around  # once around in five seconds
        starts = (0, w, w + h, 2 * w + h)
        alpha = round(self.glow * (0.72 + 0.28 * math.sin(now * 2.6)) * 25) / 25
        faded, self.alpha = alpha != self.alpha, alpha
        for i, (window, canvas, sparks, _) in enumerate(self.sides):
            if faded:
                window.attributes("-alpha", alpha)
            length = w if i in (0, 2) else h
            at = (head - starts[i] + around / 2) % around - around / 2
            if at < -400 or at > length + 400:
                continue  # the light is on another side
            for spark, half in zip(sparks, (320, 180, 70)):
                a, b = at - half, at + half
                if i in (2, 3):  # the light runs right to left, then bottom to top
                    a, b = length - b, length - a
                canvas.coords(spark, *((a, 0, b, self.THICK) if i in (0, 2) else (0, a, self.THICK, b)))


class Corner(Floating):
    """The small window at the bottom right: green while Jarvis listens to you."""

    def __init__(self, app):
        super().__init__(app)
        self.app, self.color, self.shape, self.visible = app, PANEL, None, False
        self.list = ctk.CTkLabel(self.body, text="", font=(FONT, 13), text_color=INK, justify="left", anchor="w", wraplength=330)
        self.listed = ""
        self.row = ctk.CTkFrame(self.body, fg_color="transparent")
        self.row.pack(side="bottom", fill="x")
        self.dot = ctk.CTkLabel(self.row, text="●", font=(FONT, 15), text_color=MUTED, width=16)
        self.dot.pack(side="left", padx=(16, 8), pady=14)
        self.words = ctk.CTkLabel(self.row, text="", font=(BOLD, 13), text_color=INK, width=170, anchor="w")
        self.words.pack(side="left", padx=(0, 6))
        self.buttons = ctk.CTkFrame(self.row, fg_color="transparent")
        self.buttons.pack(side="right", padx=(0, 10))

    def show(self, text: str, dot: str, green: bool) -> None:
        app = self.app
        listed = app.checklist() if app.job else ""
        shape = (app.line, app.busy, listed)
        if app.line == "off" and not (app.busy and app.live_run):
            if self.visible:
                self.withdraw()
                self.visible, self.shape = False, None
            return
        target = GREEN if green else PANEL
        if self.color != target:
            self.color = blend(self.color, target, 0.3)
            if sum(abs(int(self.color[i:i + 2], 16) - int(target[i:i + 2], 16)) for i in (1, 3, 5)) < 12:
                self.color = target
            self.body.configure(fg_color=self.color)
        if self.words.cget("text") != text:
            self.words.configure(text=text)
        dot = INK if green else dot
        if self.dot.cget("text_color") != dot:
            self.dot.configure(text_color=dot)
        if shape != self.shape:
            self.shape = shape
            if listed != self.listed:
                self.listed = listed
                self.list.configure(text=listed)
                if listed:
                    self.list.pack(side="top", fill="x", padx=18, pady=(14, 0))
                else:
                    self.list.pack_forget()
            for child in self.buttons.winfo_children():
                child.destroy()
            row = []
            if app.busy:
                row.append(("Stop", I_STOP, app.stop, INK))
            if app.line == "call":
                row.append(("Hold", I_HOLD, app.hold_call, INK))
            elif app.line == "hold":
                row.append(("Resume", I_RESUME, app.start_call, INK))
            if app.line in ("call", "hold"):
                row.append(("End call", I_END, app.end_call, "#ff8a8d" if app.line == "hold" else INK))
            elif app.line == "standby":
                row.append(("Turn the microphone off", I_CLOSE, app.line_off, SOFT))
            for name, icon, action, ink in row:
                button = icon_button(self.buttons, icon, action, 34, hover="#3a3a3a", ink=ink)
                button.pack(side="left", padx=1)
                Tip(button, name)
            self.place_at("corner")
            self.visible = True


class Job:
    """One task, done step by step."""

    def __init__(self, goal: str, task: str):
        self.goal, self.task = goal, task
        self.steps: list[phases.Step] = []
        self.cancelled = threading.Event()
        self.ran = threading.Event()  # the engine finished the step it was given
        self.result: tuple[str, str] = ("", "")
        self.label = None  # the checklist in the chat
        self.whole = ""  # state of the final check


class Question:
    """Something Jarvis may only do after a yes."""

    def __init__(self, title: str, action: str, why: str, answer, aloud: str = "May I continue?"):
        self.title, self.action, self.why, self.answer, self.aloud = title, action, why, answer, aloud
        self.asked = time.monotonic()
        self.doubted = ""  # the word a "did you mean" is about


def plain_action(action: str) -> tuple[str, str]:
    """(what the pop-up shows, the polite question Jarvis speaks) for an engine command."""
    if re.fullmatch(r"press (return|enter)", action, re.I):
        return "Press Enter", "May I press Enter?"
    if action.startswith("type "):
        return action[0].upper() + action[1:], "May I type that for you?"
    if re.match(r"(double_|right_)?click\b", action):
        return action[0].upper() + action[1:], "May I click there for you?"
    return action[:1].upper() + action[1:], "May I continue?"


# ---------------------------------------------------------------- main window
class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        self.settings = load_settings()
        self.events: queue.Queue = queue.Queue()  # work for the window's thread: (function, args)
        self.process: subprocess.Popen | None = None
        self.job: Job | None = None
        self.live_run = self.desktop_shown = False
        self.question: Question | None = None
        self.answer_keys: Hotkeys | None = None
        # off: microphone closed. standby: waits for the name. call: every sentence
        # is for Jarvis. hold: the call is paused until the name is said.
        self.line = "off"
        self.last_word = self.last_hint = 0.0
        self.waiting_tasks: list[str] = []
        self.apps: list[tuple[str, str]] = []
        self.texts: list[ctk.CTkLabel] = []
        self.steps: ctk.CTkLabel | None = None
        self.raw: list[str] = []
        self.details: ctk.CTkToplevel | None = None
        self.settings_window: SettingsWindow | None = None
        self.training: TrainingWindow | None = None
        self.profile = hearing.Profile()
        self.stranger_at = 0.0
        self.told_retrain = False
        self.explained = False
        self.last_command = ""
        self.goal = ""  # the running task as you asked for it
        self.goals: dict[str, str] = {}  # a continued task -> the goal behind it
        self.after_stop = None  # what to do once the running task has made way
        self.since = 0  # where the running task starts in self.raw
        self.meant_it: set[str] = set()  # names you said were heard right
        self.hints: dict[str, list[str]] = {}
        self.bar: AppBar | None = None
        self.levels = [0.0] * 28
        self.health = Health()
        self.health_at = 0.0

        self.title("Jarvis")
        self.minsize(290, 480)
        self.fit(self, 460, 780)
        try:
            self.iconbitmap(default=str(HERE / "jarvis.ico"))
        except tk.TclError:
            pass
        self.ear = voice.Ear(self._sentence,
                             lambda error: self.post(self.voice_failed, error),
                             self.hearing_options)
        self.speaker = Speaker(self.ear, lambda: self.settings["voice"], lambda: self.settings["address"])
        self._build()
        self.popup = Floating(self)
        self.corner = Corner(self)
        self.border = Border(self)
        self.refresh()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.hotkeys = Hotkeys({0x20: "talk"}, lambda _: self.post(self.toggle_call))
        self.greet()
        if self.hotkeys.failed:
            self.bubble("Another app already uses Ctrl+Shift+Space, so please use the phone button.", color=MUTED)
        self.after(40, self._tick)
        self.after(400, self._prepare)

    @property
    def busy(self) -> bool:
        return self.process is not None or self.job is not None

    @property
    def name(self) -> str:
        return self.settings["name"]

    @property
    def sir(self) -> str:
        """How a sentence ends when Jarvis speaks to you: ", sir", or nothing."""
        return f", {self.settings['address']}" if self.settings["address"] else ""

    def hearing_options(self) -> tuple[str, str]:
        return self.settings["speech"], self.settings["language"]

    @property
    def knows_you(self) -> bool:
        """Trained, with the microphone sound that is in use now."""
        return self.profile.trained and self.profile.mic == (self.ear.kind or "raw")

    def tune_ear(self) -> None:
        """Ignore what is much quieter than you: a video, or someone across the room."""
        level = self.profile.level if self.profile.level and self.knows_you else 0.0
        self.ear.segmenter.least = min(-32.0, max(-52.0, level - 13)) if level else -52.0

    def _sentence(self, text: str, began: float, pcm: bytes) -> None:
        """On the recognizer's thread: whose voice is it, and which words does yours usually turn into others?"""
        yours = not (self.settings["only_me"] and self.knows_you) or self.profile.is_you(pcm)
        self.post(self.heard, self.profile.correct(text), began, yours)

    @property
    def explain(self) -> str:
        """"minimal", "medium" or "full"."""
        return self.settings["explain"]

    def acknowledge(self) -> None:
        if self.explain != "minimal":
            self.say(random.choice(("Right away", "On it", "Very good", "One moment")) + f"{self.sir}.")

    def greet(self) -> None:
        hour = time.localtime().tm_hour
        part = "morning" if 4 <= hour < 12 else "afternoon" if 12 <= hour < 17 else "evening"
        self.reply(f"Good {part}{self.sir}. Press the phone button, or switch on listening and say \"{self.name}\". "
                   "After that, just talk to me.", aloud=f"Good {part}{self.sir}.")

    def fit(self, window, width: int, height: int) -> None:
        """Centre a window on the screen, smaller than asked when the screen is."""
        scale = self._get_window_scaling()
        left, top, right, bottom = work_area()
        width, height = min(width, int((right - left) / scale) - 20), min(height, int((bottom - top) / scale) - 60)
        x = left + round((right - left - width * scale) / 2)
        y = top + max(0, round((bottom - top - height * scale) / 2) - 16)
        window.geometry(f"{width}x{height}+{x}+{y}")

    def post(self, function, *args) -> None:
        self.events.put((function, args))

    def _prepare(self) -> None:
        """Load the speech model, the voice and the list of apps in the background, so the first request is quick."""
        model = self.settings["speech"]

        def work() -> None:
            from freefall.audio import local_speech

            local_speech.preload(model)
            try:
                if self.profile.trained:
                    hearing.voiceprint(bytes(range(256)) * 250)
            except Exception as error:
                self.post(self.raw.append, f"voiceprint: {error}")
            if not self.apps:
                try:
                    self.apps = voice.installed_apps()
                except Exception:
                    pass  # "open X" then goes to the model like any other task

        threading.Thread(target=work, daemon=True).start()
        if self.settings["speak"]:
            self.speaker.prepare()

    # ------------------------------------------------------------ building
    def _build(self) -> None:
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 4))
        size = round(30 * self._get_window_scaling())
        from PIL import Image, ImageTk

        with Image.open(HERE / "logo.png") as logo:
            self.logo = ImageTk.PhotoImage(logo.resize((size, size), Image.LANCZOS))
        tk.Label(head, image=self.logo, bg=BG, bd=0).pack(side="left")
        self.title_label = ctk.CTkLabel(head, text="Jarvis", font=(BOLD, 18), text_color=INK)
        self.title_label.pack(side="left", padx=10)
        for icon, action, tip in ((I_SETTINGS, self.open_settings, "Settings"), (I_LOG, self.show_details, "Details"),
                                  (I_PIN, self.toggle_pin, "Pin to the left side")):
            button = icon_button(head, icon, action)
            button.pack(side="right")
            Tip(button, tip)
            if icon == I_PIN:
                self.pin_button = button

        self.stage = ctk.CTkFrame(self, fg_color="transparent")
        self.stage.pack(fill="x", padx=16, pady=(6, 0))
        self.wave = tk.Canvas(self.stage, height=round(54 * self._get_window_scaling()), bg=BG, highlightthickness=0)
        self.wave.pack(fill="x")
        self.bars = [self.wave.create_line(0, 0, 0, 0, fill=MUTED, capstyle="round") for _ in self.levels]
        self.status = ctk.CTkLabel(self.stage, text="", font=(FONT, 13), text_color=MUTED)
        self.status.pack()
        self.call_row = ctk.CTkFrame(self.stage, fg_color="transparent")
        self.call_row.pack(pady=(8, 4))
        self.call_button = icon_button(self.call_row, I_CALL, self.toggle_call, 48, INK, SOFT, BG)
        self.call_button.pack(side="left", padx=6)
        self.hold_button = icon_button(self.call_row, I_HOLD, self.hold_or_resume, 48, RAISED, LINE, INK)
        self.listen = ctk.CTkSwitch(self.stage, text="", font=(FONT, 12), text_color=SOFT, progress_color=GREEN,
                                    fg_color=LINE, button_color=INK, button_hover_color=SOFT, command=self._listen_switched)
        self.listen.pack(pady=(2, 8))

        # From the bottom up: the PC's health, the text box, the mode. The chat gets the rest.
        self._build_health()
        entry = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=22, border_width=1, border_color=LINE)
        entry.pack(side="bottom", fill="x", padx=16, pady=(4, 8))
        self.go = icon_button(entry, I_SEND, self._typed, 34, INK, SOFT, BG)
        self.go.pack(side="right", padx=5, pady=5)
        self.entry = ctk.CTkEntry(entry, placeholder_text="Type a task", border_width=0, fg_color=PANEL, text_color=INK,
                                  placeholder_text_color=MUTED, font=(FONT, 13), height=34)
        self.entry.pack(side="left", fill="x", expand=True, padx=(14, 4), pady=5)
        self.entry.bind("<Return>", lambda _: self._typed())
        self.modes = ctk.CTkSegmentedButton(
            self, values=list(MODES.values()), font=(FONT, 12), height=28, corner_radius=14, fg_color=PANEL,
            selected_color=INK, selected_hover_color=SOFT, unselected_color=PANEL, unselected_hover_color=RAISED,
            text_color=MUTED, command=self._mode_picked)
        self.modes.pack(side="bottom", fill="x", padx=16, pady=(4, 2))
        self.about = ctk.CTkLabel(self, text="", font=(FONT, 11), text_color=MUTED, justify="left", anchor="w")
        self.about.pack(side="bottom", fill="x", padx=18, pady=(2, 0))
        self.chat = ctk.CTkScrollableFrame(self, fg_color=BG, scrollbar_button_color=RAISED, scrollbar_button_hover_color=LINE)
        self.chat.pack(fill="both", expand=True, padx=(8, 4), pady=2)
        self.bind("<Configure>", self._resized)
        self.wrap = 0

    def _build_health(self) -> None:
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.pack(side="bottom", fill="x", padx=18, pady=(0, 12))
        self.health_line = ctk.CTkLabel(box, text="", font=(FONT, 11), text_color=MUTED, anchor="w", justify="left", height=16)
        self.health_line.pack(side="bottom", fill="x", pady=(6, 0))
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x")
        self.meters = {}
        for column, name in enumerate(("Processor", "Memory", "Graphics", "Disk")):
            row.columnconfigure(column, weight=1, uniform="meters")
            cell = ctk.CTkFrame(row, fg_color="transparent")
            cell.grid(row=0, column=column, sticky="ew", padx=(0, 10 if column < 3 else 0))
            value = ctk.CTkLabel(cell, text="–", font=(BOLD, 14), text_color=INK, anchor="w", height=18)
            value.pack(fill="x")
            ctk.CTkLabel(cell, text=name, font=(FONT, 10), text_color=MUTED, anchor="w", height=14).pack(fill="x")
            meter = ctk.CTkProgressBar(cell, height=3, corner_radius=2, fg_color=LINE, progress_color=INK, width=20)
            meter.set(0)
            meter.pack(fill="x", pady=(3, 0))
            self.meters[name] = (value, meter)

    def _resized(self, event) -> None:
        if event.widget is not self:
            return
        wrap = max(180, round(event.width / self._get_window_scaling()) - 96)
        if wrap != self.wrap:
            self.wrap = wrap
            for label in (*self.texts, self.about, self.health_line):
                if label.winfo_exists():
                    label.configure(wraplength=wrap if label in self.texts else wrap + 56)

    def refresh(self) -> None:
        vendor, _, model = self.settings["provider"].partition(":")
        receiver = SERVICES[VENDOR_NAMES[vendor]][3]
        where = f"Tasks send pictures of your screen to {receiver}." if receiver else "Your screen stays on this PC."
        self.title_label.configure(text=self.name)
        self.about.configure(text=f"{model}.  {where}")
        self.listen.configure(text=f"Listen for \"{self.name}\"")
        self.modes.set(MODES[self.settings["mode"]])
        self._mode_ink()

    def _mode_ink(self) -> None:
        for label, button in self.modes._buttons_dict.items():
            button.configure(text_color=BG if label == self.modes.get() else SOFT)

    def _show_health(self) -> None:
        h = self.health
        for name, percent in (("Processor", h.cpu), ("Memory", h.memory), ("Graphics", h.gpu), ("Disk", h.disk)):
            value, meter = self.meters[name]
            value.configure(text="–" if percent is None else f"{percent:.0f}%")
            meter.set((percent or 0) / 100)
            meter.configure(progress_color=AMBER if (percent or 0) >= 90 else INK)
        well, how = h.summary()
        parts = [how, h.protection] + ([h.battery] if h.battery else [])
        self.health_line.configure(text="  ·  ".join(p.rstrip(".") for p in parts),
                                   text_color=MUTED if well and h.protected is not False else AMBER)

    # ------------------------------------------------------------ chat
    def bubble(self, text: str, who: str = "jarvis", color: str = SOFT) -> ctk.CTkLabel:
        mine = who == "you"
        frame = ctk.CTkFrame(self.chat, fg_color=BG, corner_radius=16)
        frame.pack(anchor="e" if mine else "w", pady=3, padx=4)
        label = ctk.CTkLabel(frame, text=text, font=(FONT, 13), text_color=BG, justify="left",
                             wraplength=getattr(self, "wrap", 0) or 340)
        label.pack(padx=14 if mine else 8, pady=7 if mine else 3)
        self.texts.append(label)
        if len(self.texts) > 120:
            self.texts.pop(0).master.destroy()
        self._fade(frame, label, INK if mine else BG, BG if mine else color, 0.0)
        self._scroll_down()
        return label

    def _fade(self, frame, label, back: str, ink: str, part: float) -> None:
        if not label.winfo_exists():
            return
        part = min(1.0, part + 0.17)
        eased = 1 - (1 - part) ** 2
        frame.configure(fg_color=blend(BG, back, eased))
        label.configure(text_color=ink if back != BG else blend(BG, ink, eased))
        if part < 1:
            self.after(24, self._fade, frame, label, back, ink, part)

    def _scroll_down(self) -> None:
        self.after(60, lambda: self.chat._parent_canvas.yview_moveto(1.0))

    def reply(self, text: str, color: str = SOFT, aloud: str | None = None) -> None:
        """`aloud`: what is spoken, when that differs from the text; "" for nothing."""
        self.bubble(text, color=color)
        self.say(text if aloud is None else aloud)

    def say(self, text: str) -> None:
        """At most about 20 seconds, in whole sentences: Jarvis cannot hear you while it speaks."""
        if not (self.settings["speak"] and text):
            return
        text = re.sub(r"[*_#`]+|https?://\S+", "", text).replace("\n", " ").strip()
        kept = ""
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            if kept and len(kept) + len(sentence) > 320:
                break
            kept = f"{kept} {sentence}".strip()
        self.speaker.say(kept[:400])

    def show_details(self) -> None:
        if self.details and self.details.winfo_exists():
            self.details.lift()
            return
        self.details = ctk.CTkToplevel(self, fg_color=BG)
        self.details.title("Jarvis details")
        self.details.geometry("820x480")
        self.details.box = ctk.CTkTextbox(self.details, font=("Consolas", 11), fg_color=PANEL, text_color=SOFT)
        self.details.box.pack(fill="both", expand=True, padx=12, pady=12)
        self.details.box.insert("end", "\n".join(self.raw) or "Nothing yet. Technical messages of each task appear here.")
        self.details.after(200, self.details.lift)

    # ------------------------------------------------------------ the 25-times-a-second heartbeat
    def _tick(self) -> None:
        try:
            while True:
                function, args = self.events.get_nowait()
                function(*args)
        except queue.Empty:
            pass
        now = time.monotonic()
        if self.line == "call" and not (self.busy or self.question or self.ear.busy or self.speaker.talking) \
                and now - self.last_word > CALL_IDLE_S:
            self.end_call()
        if self.question:
            left = 1 - (now - self.question.asked) / ANSWER_SECONDS
            self.popup_timer.set(max(0.0, left))
            if left <= 0:
                self.answer(False)
        self._draw(now)
        if now - self.health_at > 1.5:
            self.health_at = now
            self._show_health()
        self.after(40, self._tick)

    def _state(self) -> tuple[str, str]:
        if self.question:
            return "May I have your answer?", AMBER
        if self.busy and self.line != "call":
            return ("Working on it" if self.live_run else "Planning a preview"), BLUE
        if self.speaker.talking and self.ear.muted:
            return "Speaking", INK
        if self.line == "call":
            return ("Hearing you" if self.ear.busy else "Working, still listening" if self.busy else "Listening"), GREEN
        if self.line == "hold":
            return f"On hold. Say \"{self.name}\"", AMBER
        if self.line == "standby":
            return f"Say \"{self.name}\"", MUTED
        return "Microphone is off", MUTED

    def _draw(self, now: float) -> None:
        text, color = self._state()
        if self.status.cget("text") != text:
            self.status.configure(text=text, text_color=MUTED if color == MUTED else SOFT)
        self.corner.show(text, color, green=self.line == "call" and not self.question)
        self.border.draw(self.busy and self.live_run, now)

        speaking = self.speaker.talking and self.ear.muted
        loud = max(0.0, min(1.0, (self.ear.segmenter.level + 55) / 38)) if self.ear.on and not self.ear.muted else 0.0
        if speaking:
            loud = 0.45 + 0.35 * abs(math.sin(now * 7.3) * math.sin(now * 3.1))
        if self.state() == "iconic":
            return  # nothing to see
        width, height = self.wave.winfo_width(), int(self.wave["height"])
        count, scale = len(self.bars), self._get_window_scaling()
        gap = min(9 * scale, width / (count + 4))
        start = width / 2 - gap * (count - 1) / 2
        for i, bar in enumerate(self.bars):
            shape = math.exp(-((i - (count - 1) / 2) / (count / 3.6)) ** 2)
            idle = 0.05 + (0.05 * (1 + math.sin(now * 2 + i * 0.45)) if self.line != "off" or self.busy else 0)
            goal = idle + loud * shape * (0.55 + 0.45 * math.sin(now * 9 + i * 1.7) ** 2)
            self.levels[i] += (goal - self.levels[i]) * 0.35
            half = max(1.0, self.levels[i] * height * 0.46)
            self.wave.coords(bar, start + i * gap, height / 2 - half, start + i * gap, height / 2 + half)
            self.wave.itemconfigure(bar, fill=color if color != MUTED else "#4a4a4a", width=max(2, 3 * scale))
        busy = self.busy and not self.entry.get().strip()  # with text in the box it sends that
        if self.go.cget("text") != (I_STOP if busy else I_SEND):
            self.go.configure(text=I_STOP if busy else I_SEND)

    def _set_line(self, line: str) -> None:
        self.line = line
        self.last_word = time.monotonic()
        on_call = line in ("call", "hold")
        self.call_button.configure(text=I_END if on_call else I_CALL, fg_color=RED if on_call else INK,
                                   hover_color="#c93a3f" if on_call else SOFT, text_color=INK if on_call else BG)
        if on_call:
            self.hold_button.configure(text=I_RESUME if line == "hold" else I_HOLD)
            self.hold_button.pack(side="left", padx=6)
        else:
            self.hold_button.pack_forget()
        (self.listen.deselect if line == "off" else self.listen.select)()

    # ------------------------------------------------------------ the call
    def _open_ear(self) -> bool:
        from freefall.audio import local_speech

        if problem := local_speech.problem(self.settings["speech"]):
            self.bubble("The hearing model is not downloaded yet. You can get it in Settings.", color=AMBER)
            self.raw.append(problem)
            self.open_settings()
            return False
        try:
            self.ear.start()
        except Exception as error:
            self.bubble(f"I could not open the microphone: {error}", color=RED)
            return False
        self.tune_ear()
        if self.profile.trained and not self.knows_you and not self.told_retrain:
            self.told_retrain = True
            self.bubble("I now use a clearer microphone signal, so please train your voice once more (Settings, Train my "
                        "voice). Until then I listen to everyone.", color=AMBER)
        return True

    def _listen_switched(self) -> None:
        if not self.listen.get():
            self.line_off()
        elif self._open_ear():
            self._set_line("standby")
        else:
            self.listen.deselect()

    def line_off(self) -> None:
        self.ear.stop()
        self._set_line("off")

    def toggle_call(self) -> None:
        if self.line in ("call", "hold"):
            self.end_call()
        else:
            self.start_call()

    def hold_or_resume(self) -> None:
        if self.line == "hold":
            self.start_call()
        elif self.line == "call":
            self.hold_call()

    def start_call(self) -> None:
        if self._open_ear():
            self._set_line("call")
            self.say(f"At your service{self.sir}.")

    def hold_call(self) -> None:
        self._set_line("hold")
        self.reply(f"On hold. Say \"{self.name}\" when you want me back.", MUTED, aloud=f"I'll be right here{self.sir}.")

    def end_call(self) -> None:
        """Back to waiting for the name. A task that is running goes on; Stop ends it."""
        self.waiting_tasks.clear()
        self._set_line("standby")
        self.reply(f"Call ended. Say \"{self.name}\" to call me again.", MUTED, aloud=f"Goodbye for now{self.sir}.")

    def voice_failed(self, error: str) -> None:
        self.bubble(f"I could not work out the words: {error}", color=RED)

    def heard(self, text: str, began: float, yours: bool = True) -> None:
        if self.line == "off" or self.ear.divert:
            return
        said = voice.strip_name(text, self.name, self.profile.names)
        named = said is not None
        if not named:
            if self.line != "call" and not (self.busy and voice.intent(text) == "stop"):
                return  # not for Jarvis: forgotten, not shown or logged
            said = text
        words = voice.spoken(said)
        kind = voice.intent(said) or self.profile.commands.get(words)
        if not yours and kind != "stop":  # anyone may stop it
            if time.monotonic() - self.stranger_at > 20:
                self.stranger_at = time.monotonic()
                self.bubble("I heard someone, but it did not sound like you, so I ignored it.", color=MUTED)
            return
        asked = self.question
        if asked and asked.title == GUESS and guess.corrected(said, self.last_command, self.apps, asked.doubted):  # "no, I meant ..."
            self._close_question()
            self.bubble(said, "you")
            self.command(said, spoken=True, doubted=asked.doubted)
            return
        if asked and kind is None and voice.refuses(said):
            words, kind = said, "no"
        if asked and began < asked.asked and kind != "stop":
            return  # said before the question was on screen, so it cannot be the answer
        if named and self.line in ("standby", "hold") and kind not in ("end", "hold", "stop"):
            back = self.line == "hold" and words in voice.RESUME and not asked
            self._set_line("call")
            if back or words in voice.FILLER:
                self.say(f"At your service{self.sir}." if back else f"Yes{self.sir}?")
                return
        if words in voice.FILLER:
            if named:
                self.say(f"Yes{self.sir}?")
            return
        self.last_word = time.monotonic()
        if kind == "end":
            self.bubble(said, "you")
            self.end_call()
        elif kind == "hold":
            self.bubble(said, "you")
            self.hold_call()
        elif kind == "stop":
            self.bubble(said, "you")
            if self.busy or asked:
                self.stop()
            else:
                self.reply(f"Nothing is running{self.sir}.")
        elif asked:
            if kind:
                self.bubble(said, "you")
                self.answer(kind == "yes")
            elif self.busy and asked.title != GUESS and len(words.split()) >= 3:  # not an answer, but not nothing
                self.bubble(said, "you")
                self.command(said, spoken=True)
            elif time.monotonic() - self.last_hint > 10:
                self.last_hint = time.monotonic()
                self.reply(f"I'm waiting for your answer{self.sir}.", aloud=f"Just say yes, or no{self.sir}.")
        elif kind:
            if named:
                self.reply(f"There is nothing to approve right now{self.sir}.")
        else:
            self.bubble(said, "you")
            self.command(said, spoken=True)

    # ------------------------------------------------------------ questions
    def ask(self, question: Question) -> None:
        self.question = question
        self._stop_answer_keys()

        def pressed(name: str) -> None:  # on the shortcut's thread
            wait_keys_up()
            self.post(self._answer_to, question, name == "yes")

        self.answer_keys = Hotkeys({0x59: "yes", 0x4E: "no"}, pressed)
        self.popup.clear()
        body = self.popup.body
        self.popup_timer = ctk.CTkProgressBar(body, height=3, corner_radius=0, progress_color=INK, fg_color=LINE)
        self.popup_timer.set(1)
        self.popup_timer.pack(fill="x")
        for text, font, ink, pad in ((question.title, (FONT, 13), MUTED, (22, 2)), (question.action[:300], (BOLD, 22), INK, 0),
                                     (question.why[:300], (FONT, 12), MUTED, (6, 18))):
            ctk.CTkLabel(body, text=text, font=font, text_color=ink, justify="left", anchor="w", wraplength=420).pack(
                fill="x", padx=28, pady=pad)
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(fill="x", padx=28)
        for label, back, hover, ink, action in (
                ("Yes", INK, SOFT, BG, lambda: self._answer_to(question, True)),
                ("No", RAISED, LINE, INK, lambda: self._answer_to(question, False)),
                ("Stop everything", PANEL, RAISED, "#ff8a8d", self.stop)):
            ctk.CTkButton(row, text=label, fg_color=back, hover_color=hover, text_color=ink, font=(BOLD, 14), height=42,
                          width=136, corner_radius=21, command=action).pack(side="left", padx=(0, 10))
        spoken = {"call": "Say yes or no.  ", "off": ""}.get(self.line, f"Say \"{self.name}, yes\" or \"{self.name}, no\".  ")
        ctk.CTkLabel(body, text=f"{spoken}Keys: Ctrl+Shift+Y or Ctrl+Shift+N.", font=(FONT, 11), text_color=MUTED,
                     anchor="w").pack(fill="x", padx=28, pady=(14, 20))
        # The Start menu is drawn above every normal window, so next to it the pop-up goes to the top.
        self.popup.place_at("top" if self._start_menu_open() else "middle")
        self._keep_on_top(question)
        self.say(f"Excuse me{self.sir}. {question.aloud}")  # after the explanation, if that is still being said

    @staticmethod
    def _start_menu_open() -> bool:
        try:
            from freefall.act.focus import make_front_app

            return make_front_app().transient_front() is not None
        except Exception:
            return False

    def _keep_on_top(self, question: Question) -> None:
        if self.question is question:
            self.popup.on_top()
            self.after(400, self._keep_on_top, question)

    def _answer_to(self, question: Question, yes: bool) -> None:
        if self.question is question:
            self.answer(yes)

    def answer(self, yes: bool) -> None:
        question = self._close_question()
        if question:
            self.speaker.hush()
            self.last_word = time.monotonic()
            self.bubble(("Allowed: " if yes else "Not allowed: ") + question.action, color=MUTED)
            self.say(f"Thank you{self.sir}." if yes else f"As you wish{self.sir}.")
            question.answer(yes)
            self.after(1500, self._next)

    def _close_question(self) -> Question | None:
        question, self.question = self.question, None
        self._stop_answer_keys()
        self.popup.withdraw()
        return question

    def _stop_answer_keys(self) -> None:
        if self.answer_keys:
            self.answer_keys.stop()
            self.answer_keys = None

    # ------------------------------------------------------------ tasks
    def _mode_picked(self, label: str) -> None:
        self.settings["mode"] = next(mode for mode, name in MODES.items() if name == label)
        self._mode_ink()
        save_settings(self.settings)

    def _typed(self) -> None:
        task = " ".join(self.entry.get().split())
        if self.busy and not task:
            self.stop()
            return
        if task and not (self.question and not self.busy):
            self.entry.delete(0, "end")
            self.bubble(task, "you")
            self.command(task, spoken=False)

    def command(self, text: str, spoken: bool, doubted: str = "") -> None:
        """Work out what was meant, then do it: a name that is nearly right is put right, a doubtful one is asked about."""
        if again := guess.corrected(text, self.last_command, self.apps, doubted):
            text, heard, meant = again
            if heard and any(meant.lower() == n.lower() or set(voice.words_of(meant)) <= set(voice.words_of(n))
                   for n in guess.names_known(self.apps)):
                self.profile.remember(heard, meant)
            if self.busy:
                self.last_command = text
                self.routed(self.job or self.process, text, spoken, "change", "")
                return
            self.reply(f"My mistake{self.sir}. " + (f"{meant}, not {heard}. I'll remember that." if heard else "Let me put that right."))
        if self.busy:
            self.route(text, spoken)
            return
        if desktop.steps_of(text, self.apps):
            self.last_command = text
            self.submit(text, spoken)
            return
        text, fixes, doubt, hints = guess.understand(text, self.apps, self.meant_it, self.profile.meant)
        self.last_command = text
        for heard, name in fixes:
            self.reply(f"I take \"{heard}\" to mean {name}{self.sir}.", MUTED, aloud="" if self.explain == "minimal" else f"I believe you mean {name}{self.sir}.")
        if hints:
            self.hints[text] = hints
        if not doubt or self.busy or self.question:
            self.submit(text, spoken)
            return
        heard, name = doubt
        if self.settings["mode"] == "never":  # you do not want to be asked: take the closest name, and show it
            self.reply(f"I take \"{heard}\" to mean {name}{self.sir}.", MUTED, aloud=f"I believe you mean {name}{self.sir}.")
            self.last_command = text = text.replace(heard, name, 1)
            self.submit(text, spoken)
            return

        def go(yes: bool) -> None:
            if yes:
                self.profile.remember(heard, name)
                self.command(text.replace(heard, name, 1), spoken)
            else:
                self.meant_it.add(" ".join(voice.words_of(heard)))
                self.reply(f"Then please tell me once more{self.sir}. I'll take it just as you say it.")

        question = Question(GUESS, name, f"I heard \"{heard}\", which I don't know.", go, f"Did you mean {name}?")
        question.doubted = heard
        self.ask(question)

    # ---- something new while a task is running
    def steps_taken(self) -> str:
        if self.job:
            return "; ".join(s.name for s in self.job.steps if s.state == "done")
        steps = [m.group(1) for line in self.raw[self.since:] if (m := re.search(r"cmd [\d.]+\s+((?!say|wait|done).+)", line))]
        return "; ".join(steps[-8:])

    def route(self, text: str, spoken: bool) -> None:
        process, goal, steps = self.job or self.process, self.goal, self.steps_taken()
        if kind := router.quick(text):
            self.routed(process, text, spoken, kind, "")
            return
        provider, address = self.settings["provider"], self.settings["address"]
        vendor = provider.partition(":")[0]

        def work() -> None:
            try:
                kind, answer = router.ask_model(provider, read_key(vendor), goal, steps, text, address) or ("next", "")
            except Exception as error:
                self.post(self.raw.append, f"sorting: {type(error).__name__}: {error}")
                kind, answer = "next", ""
            self.post(self.routed, process, text, spoken, kind, answer)

        threading.Thread(target=work, daemon=True).start()

    def routed(self, process, text: str, spoken: bool, kind: str, answer: str) -> None:
        self.raw.append(f"sorting: \"{text}\" is {kind}")
        if kind == "question":
            self.reply(answer, INK)
        elif (self.job or self.process) is not process or not self.busy:  # that task ended in the meantime
            self.waiting_tasks.append(text)
            self._next()
        elif self.after_stop or kind == "next":
            if len(self.waiting_tasks) < 3:
                self.waiting_tasks.append(router.without_next(text))
                self.reply(f"I'll do that next{self.sir}.")
            else:
                self.reply("I already have three tasks waiting. Please tell me again when one is done.")
        else:
            goal, steps = self.goal, self.steps_taken()
            if kind == "change":
                self.reply(f"Understood{self.sir}. I'm changing that now.", aloud=f"Very good{self.sir}." if self.explain == "minimal" else None)
                new = router.continuing(goal, steps, text)
                self.goals[new] = f"{goal} (then the user said: {text})"
            else:
                self.reply(f"One moment{self.sir}. I'll do that, then go back to the task.")
                back = router.continuing(goal, steps)
                self.goals[back] = goal
                self.waiting_tasks.insert(0, back)
                new = text
            self.make_way(lambda: self.submit(new, spoken=False) if new in self.goals else self.command(new, spoken))

    def make_way(self, then) -> None:
        """Stop the running task, then go on with `then`."""
        job, self.job = self.job, None
        if job:
            job.cancelled.set()
            job.ran.set()
            self._show_job(job)
        self._close_question()
        if not self.process:
            self.after(300, then)
            return
        process, self.after_stop = self.process, then
        self._send(process, "stop")
        self.after(6000, lambda: self.process is process and process.poll() is None and self._kill(process))

    def _next(self) -> None:
        if self.waiting_tasks and not (self.busy or self.question):
            task = self.waiting_tasks.pop(0)
            if task in self.goals:
                self.reply(f"Now back to the task{self.sir}.", MUTED)
                self.submit(task, spoken=False)
            else:
                self.command(task, spoken=True)

    def submit(self, task: str, spoken: bool) -> None:
        if self.busy:
            self.waiting_tasks.append(task)
            return
        mode = self.settings["mode"]
        if steps := desktop.steps_of(task, self.apps):  # quick, and needs neither the model nor your screen
            doing = desktop.describe(steps)
            if mode == "preview":
                self.reply(f"Preview only{self.sir}. I would do this: {doing.lower()}.")
                return
            try:
                note = desktop.do(steps)
                if note:
                    self.reply(f"{note}{self.sir}.")
                else:
                    self.reply(f"{doing}{self.sir}.", aloud="" if self.explain == "minimal" else f"Of course{self.sir}. {doing}.")
            except Exception as error:
                self.reply(f"That did not work: {error}", "#ff8a8d", aloud=f"I'm sorry{self.sir}. That did not work.")
            self.after(1500, self._next)
            return
        self.start_job(task)

    # ---- step by step
    def start_job(self, task: str) -> None:
        provider = self.settings["provider"]
        vendor = provider.partition(":")[0]
        key_name = SERVICES[VENDOR_NAMES[vendor]][1]
        key = read_key(vendor)
        if vendor == "fake" or (key_name and not (key or os.environ.get(key_name))):
            self.run_task(task)  # the offline demo, or a missing key, which run_task explains
            return
        preview = self.settings["mode"] == "preview"
        plain = phases.own_plan(task, self.apps)
        if not plain and phases.is_simple(task):
            self.raw.append(f"simple task, done at once: {task}")
            self.run_task(task)
            return
        self.goal = self.goals.pop(task, task)
        job = self.job = Job(self.goal, task)
        self.live_run = not preview
        self.acknowledge()
        job.steps = plain
        job.label = self.bubble(self._listed(job), color=MUTED)
        if not preview and not self.bar:
            self.iconify()
        threading.Thread(target=self._work, args=(job, provider, key, preview), daemon=True).start()

    def checklist(self) -> str:
        return self._listed(self.job) if self.job else ""

    @staticmethod
    def _listed(job: Job) -> str:
        if not job.steps:
            return "Planning the steps…"
        mark = {"waiting": ("○", ""), "doing": ("▶", "  doing"), "checking": ("◌", "  checking"), "done": ("✓", "  done"),
                "unchecked": ("?", "  could not check"), "failed": ("✕", "  not done")}
        rows = [f"{mark[s.state][0]}  {i}. {s.name}{mark[s.state][1]}" for i, s in enumerate(job.steps, 1)]
        if job.whole:
            rows.append(f"{mark[job.whole][0]}  Final check{mark[job.whole][1]}")
        return "\n".join(rows)

    def _show_job(self, job: Job) -> None:
        if job.label and job.label.winfo_exists():
            job.label.configure(text=self._listed(job), text_color=SOFT)
            self._scroll_down()

    def _mark(self, job: Job, step, state: str, note: str = "") -> None:
        """On the job's thread: a new state for a step, or for the final check when `step` is None."""
        if step is None:
            job.whole = state
        else:
            step.state, step.note = state, note
        self.post(self.raw.append, f"step: {step.name if step else 'Final check'}: {state}{': ' + note if note else ''}")
        self.post(self._show_job, job)

    def _work(self, job: Job, provider: str, key: str | None, preview: bool) -> None:
        """The whole task, on its own thread."""
        try:
            try:
                job.steps = job.steps or phases.make_plan(provider, key, job.task, self.apps)
            except Exception as error:
                self.post(self._job_ended, job, "failed", self.why_ended(f"Ended (failed): {type(error).__name__} {error}"))
                return
            if not job.steps:  # no usable plan: one step, still checked
                job.steps = [phases.Step("screen", job.goal[:50], instruction=job.task, check=job.goal)]
            if job.cancelled.is_set():
                return
            local = all(s.do in ("app", "site", "watch") for s in job.steps)  # each one is proven without AI, so together they are too
            if job.steps[-1].do != "look" and not (local and len(job.steps) == 1):
                job.whole = "waiting"
            self.post(self._show_job, job)
            if preview:
                self.post(self._job_ended, job, "preview", "")
                return
            if len(job.steps) > 1 and self.explain == "full":
                self.post(self.say, f"I'll do this in {len(job.steps)} steps{self.sir}, and check each one.")
            finished = ""
            before = None
            for step in job.steps:
                last = step is job.steps[-1]
                ok = False
                for attempt in (1, 2):
                    self._mark(job, step, "doing", step.note)  # why the first try failed, for the second
                    fatal = self._do_step(job, step, before, attempt)
                    if job.cancelled.is_set():
                        return
                    if fatal:
                        self._mark(job, step, "failed", fatal)
                        self.post(self._job_ended, job, "failed", fatal)
                        return
                    if step.do == "look":
                        self._mark(job, step, "done")
                        ok = True
                        break
                    self._mark(job, step, "checking", step.note)
                    ok, finished = self._check_step(job, step, provider, key, last)
                    if job.cancelled.is_set():
                        return
                    if ok:
                        break
                if not ok:
                    self._mark(job, step, "failed", step.note)
                    number = job.steps.index(step) + 1
                    self.post(self._job_ended, job, "failed", f"I'm sorry{self.sir}. Step {number}, {step.name}, did not work, "
                              f"although I tried twice. {step.note} So I stopped there.")
                    return
                before = step
            if all(s.do in ("app", "site", "watch") and s.state == "done" for s in job.steps):
                finished = job.steps[-1].note
            if job.whole and not finished:
                self._mark(job, None, "checking")
                try:
                    _, whole, seen = phases.check_screen(provider, key, None, job.goal)
                    finished = seen if whole else ""
                    if not whole:
                        self._mark(job, None, "failed", seen)
                        self.post(self._job_ended, job, "failed", f"Each step worked{self.sir}, but I don't think the whole task is "
                                  f"complete. {seen}")
                        return
                except Exception as error:
                    self._mark(job, None, "unchecked", f"{type(error).__name__}: {error}")
                    self.post(self._job_ended, job, "unchecked", "")
                    return
            if job.whole:
                self._mark(job, None, "done", finished)
            unsure = any(s.state == "unchecked" for s in job.steps)
            self.post(self._job_ended, job, "unchecked" if unsure else "done", finished)
        except Exception as error:
            self.post(self._job_ended, job, "failed", f"I'm sorry{self.sir}. Something went wrong: {type(error).__name__}: {error}")

    def _do_step(self, job: Job, step, before, attempt: int) -> str:
        """Do one step. Returns why the task must end here, or ""."""
        try:
            if step.do == "app" and phases.open_app(step, self.apps):
                return ""
            if step.do == "watch":
                try:
                    phases.open_site(step, same_tab=before is not None and before.do == "site")
                    return ""
                except Exception as error:  # YouTube could not be asked: show the results and click one, as a person would
                    self.post(self.raw.append, f"first video: {type(error).__name__}: {error}")
                    results = phases.Step("site", step.name, "youtube", step.search, step.browser)
                    phases.open_site(results, same_tab=False)
                    phases.check_site(results)
                    step.do = "screen"
            if step.do == "site":
                phases.open_site(step, same_tab=attempt == 1 and before is not None and before.do == "site")
                return ""
        except OSError as error:
            step.note = str(error)
        what = step.instruction or f"Open {step.target}"
        text = (f"{what}. This is one step of a larger task (\"{job.goal[:300]}\"). Do only this step, then write done; "
                "the other steps are taken care of.") if len(job.steps) > 1 else job.task
        if attempt == 2:
            text += f" A first try did not work: {step.note} Look carefully at the screen, and do it another way."
        job.ran.clear()
        self.post(self._run_step, job, text)
        while not job.ran.wait(0.5):
            if job.cancelled.is_set():
                return ""
        status, why = job.result
        if status in ("done", "unverified", "") or job.cancelled.is_set():
            time.sleep(0.8)
            return ""
        if (status == "stopped" and " failed" not in why) or "429" in why or "quota" in why.lower():  # your decision, or the service's limit
            return self.why_ended(f"Ended ({status}): {why}")
        step.note = why
        return ""

    def _run_step(self, job: Job, text: str) -> None:
        if self.job is not job or job.cancelled.is_set():
            job.ran.set()
            return
        job.result = ("", "")
        self.run_task(text)
        if not self.process:
            job.result = ("failed", "the engine could not start")
            job.ran.set()

    def _check_step(self, job: Job, step, provider: str, key: str | None, last: bool) -> tuple[bool, str]:
        """(the step is complete, what proves that the whole task is)."""
        if step.do == "watch":
            ok, step.note = phases.check_watch(step, lambda: self.speaker.talking)
            if ok:
                self._mark(job, step, "done", step.note)
            return ok, ""
        if step.do in ("app", "site"):
            ok, step.note = (phases.check_app if step.do == "app" else phases.check_site)(step)
            if ok:
                self._mark(job, step, "done", step.note)
                return True, ""
        if not step.check:
            step.check = (f"{step.target} is open and in front" if step.do == "app"
                          else f"{step.target} is open" + (f" and shows results for {step.search}" if step.search else ""))
        try:
            ok, whole, step.note = phases.check_screen(provider, key, step, job.goal)
        except Exception as error:
            self._mark(job, step, "unchecked", f"{type(error).__name__}: {error}")
            return True, ""
        if ok:
            self._mark(job, step, "done", step.note)
        return ok, step.note if ok and whole and last else ""

    def _job_ended(self, job: Job, how: str, text: str) -> None:
        if self.job is not job:
            return
        self._show_job(job)
        self.job = None
        self.last_word = time.monotonic()
        if how == "done" and job.steps[-1].do == "look":
            pass  # the answer was already given
        elif how == "done":
            self.reply(f"All done{self.sir}, and checked. {text}", INK, aloud=f"All done{self.sir}." if self.explain == "minimal" else None)
        elif how == "preview":
            self.reply(f"This is what I would do{self.sir}. Nothing was touched.", SOFT)
        elif how == "unchecked":
            self.reply(f"I've been through every step{self.sir}, but I could not check them all, so please have a look.", AMBER)
        else:  # the first two sentences say what did not work
            self.reply(text, "#ff8a8d", aloud=" ".join(re.split(r"(?<=[.!?])\s+", text)[:2]) if self.explain == "minimal" else None)
        self._next()

    def run_task(self, task: str) -> None:
        mode, provider = self.settings["mode"], self.settings["provider"]
        vendor = provider.partition(":")[0]
        if vendor == "fake" and mode != "preview":
            self.reply("The offline demo only works in Preview.", AMBER)
            return
        key_name = SERVICES[VENDOR_NAMES[vendor]][1]
        env = dict(os.environ, PYTHONIOENCODING="utf-8", FREEFALL_WINDOW_PID=str(os.getpid()),
                   JARVIS_ADDRESS=self.settings["address"], JARVIS_EXPLAIN=self.explain, JARVIS_HINTS=", ".join(self.hints.pop(task, [])))
        if key_name:
            if key := read_key(vendor):
                env[key_name] = key
            elif not env.get(key_name):
                self.reply("This service needs an API key. Please add it in Settings.", AMBER)
                self.open_settings()
                return
        flags = {"preview": ["--dry-run"], "ask": ["--live", "--yes-live"],
                 "never": ["--live", "--yes-live", "--no-confirm"]}[mode]
        self.live_run = mode != "preview"
        if not self.job:
            self.goal = self.goals.pop(task, task)
        self.raw += ["", f"=== {task}"]
        self.since = len(self.raw)
        try:
            self.process = subprocess.Popen(
                [str(PYTHON), "-u", str(HERE / "runner.py"), "run", *flags, "--provider", provider, "--decider", "local",
                 "--runs-dir", str(RUNS_DIR), f"--text={task}"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", env=env, cwd=str(HERE), creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as error:
            self.reply(f"I could not start: {error}", RED, aloud=f"I'm sorry{self.sir}. That did not work.")
            return
        self.steps, self.desktop_shown, self.explained = None, False, False
        if not self.job:
            self.acknowledge()
        threading.Thread(target=self._read, args=(self.process,), daemon=True).start()
        if self.live_run:
            if self.bar:
                user32.SetWindowDisplayAffinity(top_window(self), 0x11)  # your chat stays out of the pictures
            else:
                self.iconify()  # give the screen and keyboard back to the app you were using

    def _read(self, process: subprocess.Popen) -> None:
        for line in process.stdout:
            self.post(self._line, process, line.rstrip())
        self.post(self._ended, process, process.wait())

    def _line(self, process: subprocess.Popen, line: str) -> None:
        if self.after_stop and line.startswith("@@"):
            return  # this task is making way for something else
        if line.startswith("@@CONFIRM "):
            asked = json.loads(line[10:])
            shown, aloud = plain_action(asked["action"])
            self.ask(Question("May I do this?", shown, f"Why I ask: {asked['reason']}",
                              lambda yes: self._send(process, f"answer {asked['id']} {'yes' if yes else 'no'}"), aloud))
            return
        if line.startswith(("@@SAY ", "@@ANSWER ")):
            said = json.loads(line.partition(" ")[2])
            matters = line.startswith("@@ANSWER") or "?" in said  # an answer or a question, not a running comment
            self.raw.append(f"say: {said}")
            self.explained = True
            self.steps = None  # the next steps go below what was said
            if matters or self.explain == "full":
                self.reply(said, INK)
            elif self.explain == "medium":
                self.reply(said, MUTED, aloud="")
            return
        if line == "@@CONFIRM_CLOSED":
            self._close_question()
            return
        if not line.strip():
            return
        self.raw.append(line)
        if len(self.raw) > 3000:
            self.since = max(0, self.since - (len(self.raw) - 3000))
            del self.raw[:-3000]
        if self.details and self.details.winfo_exists():
            self.details.box.insert("end", "\n" + line)
            self.details.box.see("end")
        if self.after_stop or not (shown := friendly(line, self.live_run)):
            return
        text, tag = shown[0].replace("Freefall", self.name), shown[1]
        if self.job:
            if tag == "bad" and (ended := re.match(r"Ended \((.*?)\): (.*)", text, re.S)):
                self.job.result = (ended.group(1), ended.group(2))
            elif tag == "good":
                self.job.result = ("done", text)
            return  # the checklist shows how it goes; Details has every line
        if "the desktop is already showing" in text:
            text, tag = f"The desktop is showing{self.sir}.", "good"
            self.desktop_shown = True
        elif self.desktop_shown and tag == "bad" and text.startswith("Ended"):
            return  # the run ended there because nothing was left to do
        if tag in ("step", "muted"):
            if self.steps is None:
                self.steps = self.bubble(text, color=MUTED)
            elif not self.steps.cget("text").endswith(text):
                self.steps.configure(text=self.steps.cget("text") + "\n" + text)
                self._scroll_down()
        elif tag == "bad":
            ended = text.startswith("Ended")
            self.reply(self.why_ended(text) if ended else text, "#ff8a8d", aloud=None if ended else "")
        elif text.startswith("Explained"):
            pass  # a question: the answer itself was already given
        else:
            self.reply(text, aloud=f"All done{self.sir}." if tag == "good" and self.explain == "minimal" else None)

    def why_ended(self, text: str) -> str:
        """Why a task stopped, in words. `text` is "Ended (status): reason"."""
        status, _, why = text.removeprefix("Ended (").partition("): ")
        if "took over" in why:
            return f"I stopped because you started using the mouse or keyboard{self.sir}."
        if why.endswith("denied"):
            return f"I stopped there, because that step was not allowed{self.sir}. Tell me if you would like it done another way."
        if "kill switch" in why.lower() or why.startswith("esc"):
            return f"Stopped, as you asked{self.sir}."
        if status == "stopped":
            return f"I stopped before finishing{self.sir}. {why}"
        if "429" in why or "quota" in why.lower() or "rate limit" in why.lower():
            return f"The AI service says its usage limit is reached{self.sir}. Please wait a little, or choose another model."
        return f"I'm sorry{self.sir}. That did not work. {why[:200]}"

    @staticmethod
    def _send(process: subprocess.Popen, line: str) -> None:
        try:
            process.stdin.write(line + "\n")
            process.stdin.flush()
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        self.waiting_tasks.clear()
        self.after_stop = None
        question = self._close_question()
        process = self.process
        job, self.job = self.job, None
        if job:
            job.cancelled.set()
            job.ran.set()
            self._show_job(job)
        if not process:
            if question:
                question.answer(False)
            if job:
                self.speaker.hush()
                self.reply(f"Stopped{self.sir}.", MUTED)
            return
        self._send(process, "stop")
        self.speaker.hush()
        self.reply(f"Stopping{self.sir}.", MUTED)

        def force() -> None:
            if self.process is process and process.poll() is None:
                self._kill(process)

        self.after(6000, force)

    @staticmethod
    def _kill(process: subprocess.Popen) -> None:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)

    def _ended(self, process: subprocess.Popen, code: int) -> None:
        if self.process is not process:
            return
        self.process = None
        self.last_word = time.monotonic()
        user32.SetWindowDisplayAffinity(top_window(self), 0)
        self._close_question()
        then, self.after_stop = self.after_stop, None
        if then:
            then()
        elif self.job:
            self.job.ran.set()
        else:
            self._next()

    # ------------------------------------------------------------ the pinned sidebar
    def toggle_pin(self) -> None:
        self.unpin() if self.bar else self.pin()

    def pin(self) -> None:
        """Fill the left fifth of the screen. Windows keeps other windows out of a space reserved this way."""
        width, height = screen_size()
        self.withdraw()
        self.overrideredirect(True)
        self.deiconify()
        self.update()
        bar = AppBar(cbSize=ctypes.sizeof(AppBar), hWnd=top_window(self), uCallbackMessage=0x8000 + 77, uEdge=0)
        shell32.SHAppBarMessage(0, ctypes.byref(bar))  # new
        bar.rc = wintypes.RECT(0, 0, max(round(width * 0.2), round(290 * self._get_window_scaling())), height)
        wide = bar.rc.right
        shell32.SHAppBarMessage(2, ctypes.byref(bar))  # where is there room (above the taskbar)?
        bar.rc.right = bar.rc.left + wide
        shell32.SHAppBarMessage(3, ctypes.byref(bar))  # take it
        self.bar = bar
        rc = bar.rc
        tk.Wm.wm_geometry(self, f"{rc.right - rc.left}x{rc.bottom - rc.top}+{rc.left}+{rc.top}")
        self.pin_button.configure(text=I_UNPIN)
        self.corner.shape = None

    def _release_side(self) -> None:
        if self.bar:
            shell32.SHAppBarMessage(1, ctypes.byref(self.bar))  # give the space back
            self.bar = None

    def unpin(self) -> None:
        self._release_side()
        self.withdraw()
        self.overrideredirect(False)
        self.fit(self, 460, 780)
        self.deiconify()
        self.pin_button.configure(text=I_PIN)
        self.corner.shape = None

    # ------------------------------------------------------------ other windows
    def open_settings(self) -> None:
        if self.state() == "iconic":
            self.deiconify()
        if self.settings_window and self.settings_window.winfo_exists():
            self.settings_window.lift()
        else:
            self.settings_window = SettingsWindow(self)

    def train(self) -> None:
        if self.state() == "iconic":
            self.deiconify()
        if self.training and self.training.winfo_exists():
            self.training.lift()
        else:
            self.training = TrainingWindow(self)

    def close(self) -> None:
        if self.busy and not messagebox.askyesno("Close Jarvis?", "A task is running. Stop it and close?", parent=self):
            return
        self._release_side()
        self.ear.stop()
        self.speaker.hush()
        process = self.process
        if process:
            self._send(process, "stop")
            try:
                process.wait(4)
            except subprocess.TimeoutExpired:
                self._kill(process)
        self._stop_answer_keys()
        self.hotkeys.stop()
        self.destroy()


class SettingsWindow(ctk.CTkToplevel):
    def __init__(self, app: App):
        super().__init__(app, fg_color=BG)
        self.app = app
        self.models: list[str] = []
        self.title("Jarvis settings")
        self.minsize(480, 480)
        app.fit(self, 520, 760)
        vendor, _, model = app.settings["provider"].partition(":")

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.pack(side="bottom", fill="x", padx=22, pady=16)
        ctk.CTkButton(buttons, text="Save", width=110, height=40, corner_radius=12, font=(BOLD, 14), fg_color=INK,
                      hover_color=SOFT, text_color=BG, command=self._save).pack(side="right")
        ctk.CTkButton(buttons, text="Cancel", width=100, height=40, corner_radius=12, font=(FONT, 14), fg_color=RAISED,
                      hover_color=LINE, command=self.destroy).pack(side="right", padx=10)
        self.error = ctk.CTkLabel(buttons, text="", font=(FONT, 12), text_color=RED, wraplength=220, justify="left")
        self.error.pack(side="left")
        self.page = ctk.CTkScrollableFrame(self, fg_color=BG)
        self.page.pack(fill="both", expand=True, padx=(10, 4), pady=(8, 0))

        card = self._card("Name", "Say this name to call. Two or more syllables work best.")
        self.name_box = ctk.CTkEntry(card, font=(FONT, 14), height=36, fg_color=RAISED, border_width=0, text_color=INK)
        self.name_box.insert(0, app.name)
        self.name_box.pack(fill="x", padx=16, pady=(4, 6))
        ctk.CTkLabel(card, text="What it calls you (empty for nothing)", font=(FONT, 12), text_color=INK, anchor="w").pack(
            fill="x", padx=16)
        self.address = ctk.CTkEntry(card, font=(FONT, 14), height=36, fg_color=RAISED, border_width=0, text_color=INK)
        self.address.insert(0, app.settings["address"])
        self.address.pack(fill="x", padx=16, pady=(4, 14))

        card = self._card("Model", "The AI that looks at your screen and decides what to do.")
        self.service = self._menu(card, list(SERVICES), VENDOR_NAMES[vendor], lambda _: self._service_picked())
        self.model = ctk.CTkComboBox(card, values=[], font=(FONT, 13), height=36, fg_color=RAISED, border_width=0,
                                     button_color=LINE, text_color=INK, dropdown_fg_color=RAISED)
        self.model.set(model)
        self.model.pack(fill="x", padx=16, pady=(4, 0))
        self.model._entry.bind("<KeyRelease>", lambda _: self._filter())
        self.model_note = ctk.CTkLabel(card, text="", font=(FONT, 11), text_color=MUTED, anchor="w", justify="left",
                                       wraplength=420)
        self.model_note.pack(fill="x", padx=16)
        self.key_row = ctk.CTkFrame(card, fg_color="transparent")
        self.key_note = ctk.CTkLabel(self.key_row, text="", font=(FONT, 12), text_color=INK, anchor="w")
        self.key_note.pack(fill="x")
        self.key = ctk.CTkEntry(self.key_row, show="•", font=(FONT, 14), height=36, fg_color=RAISED, border_width=0,
                                text_color=INK)
        self.key.pack(side="left", fill="x", expand=True)
        self.remove = ctk.CTkButton(self.key_row, text="Remove", width=80, height=36, fg_color=RAISED, hover_color=LINE,
                                    font=(FONT, 12), command=self._remove_key)
        self.remove.pack(side="left", padx=(8, 0))
        self.model_end = ctk.CTkFrame(card, fg_color="transparent", height=10)
        self.model_end.pack(fill="x", padx=16)

        card = self._card("Explanations", "How much Jarvis tells you while it works. The checklist always shows.")
        self.explain = self._menu(card, list(EXPLAIN.values()), EXPLAIN[app.settings["explain"]], None)
        ctk.CTkFrame(card, fg_color="transparent", height=10).pack()

        card = self._card("Your voice", "Read a few sentences, and Jarvis learns your voice and how you say things.")
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16, pady=(8, 2))
        ctk.CTkButton(row, text="Train my voice", width=130, height=34, corner_radius=12, font=(BOLD, 13), fg_color=INK,
                      hover_color=SOFT, text_color=BG, command=self._train).pack(side="left")
        self.forget = ctk.CTkButton(row, text="Forget my voice", width=120, height=34, corner_radius=12, font=(FONT, 12),
                                    fg_color=RAISED, hover_color=LINE, command=self._forget)
        self.forget.pack(side="left", padx=8)
        self.only_me = ctk.CTkSwitch(card, text="Answer only to my voice", font=(FONT, 13), text_color=INK, progress_color=GREEN)
        self.only_me.pack(anchor="w", padx=16, pady=(8, 0))
        if app.settings["only_me"]:
            self.only_me.select()
        self.trained = ctk.CTkLabel(card, text="", font=(FONT, 11), text_color=MUTED, anchor="w", justify="left", wraplength=420)
        self.trained.pack(fill="x", padx=16, pady=(2, 12))
        self._trained_state()

        card = self._card("Voice", "Your voice is turned into text on this PC and is never saved.")
        self.speech = self._menu(card, list(SPEECH.values()), SPEECH[app.settings["speech"]],
                                 lambda _: self._speech_state())
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=16)
        self.speech_note = ctk.CTkLabel(row, text="", font=(FONT, 11), text_color=MUTED, anchor="w")
        self.speech_note.pack(side="left")
        self.download = ctk.CTkButton(row, text="Download", width=90, height=28, fg_color=RAISED, hover_color=LINE,
                                      font=(FONT, 12), command=self._download)
        self.download.pack(side="right")
        ctk.CTkLabel(card, text="Language you speak", font=(FONT, 12), text_color=INK, anchor="w").pack(
            fill="x", padx=16, pady=(8, 0))
        self.language = self._menu(card, list(LANGUAGES.values()),
                                   LANGUAGES.get(app.settings["language"], LANGUAGES["auto"]), None)
        ctk.CTkLabel(card, text="Jarvis's voice", font=(FONT, 12), text_color=INK, anchor="w").pack(
            fill="x", padx=16, pady=(8, 0))
        self.voice = self._menu(card, list(VOICES.values()), VOICES[app.settings["voice"]], None)
        self.speak = ctk.CTkSwitch(card, text="Answer out loud", font=(FONT, 13), text_color=INK, progress_color=GREEN)
        self.speak.pack(anchor="w", padx=16, pady=(10, 14))
        if app.settings["speak"]:
            self.speak.select()

        self._service_picked(keep=True)
        self._speech_state()
        self.after(250, lambda: self.winfo_exists() and (self.lift(), self.focus_force()))

    def _card(self, title: str, text: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.page, fg_color=PANEL, corner_radius=16)
        card.pack(fill="x", padx=6, pady=7)
        ctk.CTkLabel(card, text=title, font=(BOLD, 16), text_color=INK, anchor="w").pack(fill="x", padx=16, pady=(12, 0))
        ctk.CTkLabel(card, text=text, font=(FONT, 12), text_color=MUTED, anchor="w", justify="left", wraplength=420).pack(
            fill="x", padx=16)
        return card

    @staticmethod
    def _menu(card, values: list[str], value: str, command) -> ctk.CTkOptionMenu:
        menu = ctk.CTkOptionMenu(card, values=values, command=command, font=(FONT, 13), height=36, fg_color=RAISED,
                                 button_color=LINE, button_hover_color=MUTED, text_color=INK,
                                 dropdown_fg_color=RAISED, dropdown_text_color=INK, dropdown_hover_color=LINE)
        menu.set(value)
        menu.pack(fill="x", padx=16, pady=(8, 2))
        return menu

    def _vendor(self) -> str:
        return SERVICES[self.service.get()][0]

    def _service_picked(self, keep: bool = False) -> None:
        vendor, key_name, suggested, _ = SERVICES[self.service.get()]
        self.models = list(suggested)
        self.model.configure(values=self.models)
        if not keep:
            self.model.set(suggested[0] if suggested else "")
        self.model_note.configure(text="Looking for models…")
        self.error.configure(text="")
        self.key.delete(0, "end")
        if key_name:
            self._key_state()
            self.key_row.pack(fill="x", padx=16, pady=(6, 0), before=self.model_end)
        else:
            self.key_row.pack_forget()

        def work() -> None:
            self.app.post(self._listed, vendor, *list_models(vendor))

        threading.Thread(target=work, daemon=True).start()

    def _listed(self, vendor: str, models: list[str], note: str) -> None:
        if not self.winfo_exists() or self._vendor() != vendor:
            return
        self.model_note.configure(text=note)
        if models:
            first = [m for m in self.models if m in models]
            self.models = first + [m for m in models if m not in first]
            self.model.configure(values=self.models[:25])
            if not self.model.get():
                self.model.set(models[0])

    def _filter(self) -> None:
        typed = self.model.get().lower()
        self.model.configure(values=[m for m in self.models if typed in m.lower()][:25] or self.models[:25])

    def _key_state(self) -> None:
        saved = read_key(self._vendor()) is not None
        self.key_note.configure(text="API key: saved. Paste a new one to replace it." if saved
                                else "API key (kept in Windows Credential Manager)")
        self.remove.configure(state="normal" if saved else "disabled")

    def _remove_key(self) -> None:
        if messagebox.askyesno("Remove key?", f"Remove the saved key for {self.service.get()}?", parent=self):
            delete_key(self._vendor())
            self._key_state()

    def _trained_state(self) -> None:
        known = self.app.profile.trained
        old = known and not self.app.knows_you
        self.forget.configure(state="normal" if known else "disabled")
        self.trained.configure(text="Please train again: the microphone signal is a clearer one now." if old
                               else "Trained. Anyone can still say \"stop\"." if known
                               else "Not trained yet, so Jarvis listens to everyone.")

    def _train(self) -> None:
        self.destroy()
        self.app.train()

    def _forget(self) -> None:
        if messagebox.askyesno("Forget your voice?", "Delete what Jarvis learned about your voice?", parent=self):
            self.app.profile.forget()
            self._trained_state()

    def _speech(self) -> str:
        return next(model for model, name in SPEECH.items() if name == self.speech.get())

    def _speech_state(self) -> None:
        from freefall.audio import local_speech

        problem = local_speech.problem(self._speech())
        self.speech_note.configure(text="Not downloaded yet (from huggingface.co)" if problem else "Downloaded and ready")
        self.download.configure(state="normal" if problem else "disabled")

    def _download(self) -> None:
        model = self._speech()
        self.download.configure(state="disabled")
        self.speech.configure(state="disabled")

        def show(text: str) -> None:
            if self.winfo_exists():
                self.speech_note.configure(text=text)

        def done(error: str | None) -> None:
            if self.winfo_exists():
                self.speech.configure(state="normal")
                self._speech_state()
                if error:
                    self.speech_note.configure(text=f"Download failed: {error}")

        def work() -> None:
            from freefall.audio import local_speech

            try:
                local_speech.install(model, lambda part: self.app.post(show, f"Downloading… {part:.0%}"))
                self.app.post(done, None)
            except Exception as error:
                self.app.post(done, str(error))

        threading.Thread(target=work, daemon=True).start()

    def _save(self) -> None:
        name = " ".join(self.name_box.get().split())
        vendor, model, key = self._vendor(), self.model.get().strip(), self.key.get().strip()
        if len("".join(voice.words_of(name))) < 3:
            self.error.configure(text="Choose a name with at least 3 letters.")
            return
        if voice.intent(name) or voice.spoken(name) in voice.FILLER:
            self.error.configure(text="That word is already a voice command. Choose another name.")
            return
        if not model:
            self.error.configure(text="Choose or type a model first.")
            return
        if key:
            try:
                write_key(vendor, key)
            except Exception as error:
                self.error.configure(text=f"The key could not be saved: {error}")
                return
        self.app.settings.update(
            name=name, address=" ".join(self.address.get().split())[:30], provider=f"{vendor}:{model}", speech=self._speech(),
            speak=bool(self.speak.get()), only_me=bool(self.only_me.get()),
            explain=next(code for code, label in EXPLAIN.items() if label == self.explain.get()),
            voice=next(code for code, label in VOICES.items() if label == self.voice.get()),
            language=next(code for code, label in LANGUAGES.items() if label == self.language.get()))
        save_settings(self.app.settings)
        self.app.refresh()
        self.app._prepare()
        self.app.bubble("Settings saved.", color=MUTED)
        self.destroy()


def main() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # before the first window, so sizes are real pixels
    except (AttributeError, OSError):
        pass
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Jarvis.Window")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "JarvisWindowOpen")
    if ctypes.get_last_error() == 183:  # already open: show that one
        hwnd = ctypes.windll.user32.FindWindowW("TkTopLevel", "Jarvis")
        if hwnd:
            ctypes.windll.user32.ShowWindow(wintypes.HWND(hwnd), 9)
            ctypes.windll.user32.SetForegroundWindow(wintypes.HWND(hwnd))
        return
    ctk.set_appearance_mode("dark")
    app = App()
    if "--settings" in sys.argv:
        app.after(300, app.open_settings)
    if "--train" in sys.argv:
        app.after(300, app.train)
    app.mainloop()


if __name__ == "__main__":
    main()
