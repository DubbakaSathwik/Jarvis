"""Runs one task on the Freefall engine for the Jarvis window (jarvis.pyw).

Same code path as `freefall run`. Only the terminal parts are replaced:
- a safety question is sent to the window as one "@@CONFIRM {json}" line and
  answered on stdin ("answer <id> yes|no"); no answer in 60 s is a no;
- moving the mouse to answer, and clicking Jarvis's own windows, is not taken
  for you taking over. Any other click, scroll or key still is;
- the engine is told it is Jarvis, starts each run with an empty task list, and
  cannot press Win+D (which toggles) twice in a row;
- "stop" on stdin, or the window going away, triggers Freefall's own kill switch.
"""

import asyncio
import ctypes
import json
import os
import sys
import threading
import time
from ctypes import wintypes

import freefall.act.focus as focus
import freefall.cli as cli
import freefall.brain.prompt as prompt
import freefall.safety as safety
import freefall.tasks as tasks
from freefall.redact import redact_value
from freefall.safety.gate import SafetyGate, Verdict, describe_command
from freefall.safety.killswitch import KillSwitch

CONFIRM_SECONDS = 60
MOUSE_GRACE_S = 1.5  # the hand is still moving just after it clicked an answer
WINDOW_PID = int(os.environ.get("FREEFALL_WINDOW_PID", "0"))

_switches: list[KillSwitch] = []
_stop_asked = threading.Event()
_waiting: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Future]] = {}
_next_id = 0
_answered = threading.Event()
_closed_at = float("-inf")


class WindowKillSwitch(KillSwitch):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _switches.append(self)
        if _stop_asked.is_set():
            self.trigger("Stop pressed")


def _settle(future: asyncio.Future, value) -> None:
    if not future.done():
        future.set_result(value)


def stop() -> None:
    _stop_asked.set()
    for switch in _switches:
        switch.trigger("Stop pressed")
    for loop, future in list(_waiting.values()):
        loop.call_soon_threadsafe(_settle, future, False)


def read_window() -> None:
    for line in sys.stdin:
        words = line.split()
        if words == ["stop"]:
            stop()
        elif len(words) == 3 and words[0] == "answer" and words[1].isdigit():
            # An answer to an earlier question has another id and is ignored.
            waiting = _waiting.get(int(words[1]))
            if waiting:
                loop, future = waiting
                loop.call_soon_threadsafe(_settle, future, words[2] == "yes")
    stop()  # the window closed


async def window_confirm(cmd, verdict) -> bool:
    global _next_id, _closed_at
    _next_id += 1
    number = _next_id
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    _waiting[number] = (loop, future)
    _answered.clear()
    try:
        question = {"id": number, "action": describe_command(cmd), "reason": verdict.reason}
        print("@@CONFIRM " + json.dumps(question), flush=True)
        ok = await asyncio.wait_for(future, CONFIRM_SECONDS)
        _answered.set()
        return ok and not _stop_asked.is_set()
    except (TimeoutError, asyncio.TimeoutError):
        return False
    finally:
        _closed_at = time.monotonic()
        _waiting.pop(number, None)
        print("@@CONFIRM_CLOSED", flush=True)


_make_front_app = focus.make_front_app


def make_front_app():
    """Freefall reads the front app right after an answer to learn which app the
    user answered in. Answers go to Jarvis (voice, shortcut or its
    pop-up) without its window coming to the front, so that one read reports
    its pid. The later checks still read the real front app, and refuse if it changed."""
    reader = _make_front_app()
    if reader is None or not WINDOW_PID:
        return reader
    real = reader.front_pid

    def front_pid():
        if _answered.is_set():
            _answered.clear()
            return WINDOW_PID
        return real()

    reader.front_pid = front_pid
    return reader


def _over_jarvis_window() -> bool:
    user32 = ctypes.windll.user32
    point, pid = wintypes.POINT(), wintypes.DWORD()
    user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [wintypes.POINT], wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    if not WINDOW_PID or not user32.GetCursorPos(ctypes.byref(point)):
        return False
    user32.GetWindowThreadProcessId(user32.WindowFromPoint(point), ctypes.byref(pid))
    return pid.value == WINDOW_PID


def part_of_answer(kind: str) -> bool:
    if kind == "mouse_move":
        return bool(_waiting) or time.monotonic() - _closed_at < MOUSE_GRACE_S
    return kind == "mouse_down" and _over_jarvis_window()


_watch_user_input = cli.watch_user_input


def watch_user_input(brain, executor, loop):
    takeover = _watch_user_input(brain, executor, loop)

    def on_user_input(kind, keycode=None, at=None):
        if not part_of_answer(kind):
            takeover(kind, keycode, at)

    return on_user_input


DESKTOP_SHOWN = "the desktop is already showing, and pressing it again would bring the windows back"


class JarvisGate(SafetyGate):
    """Win+D shows the desktop, and a second one undoes it. A model that checks its
    work by pressing it again would flip the screen back and forth."""

    showed_desktop = False

    async def finalize(self, cmd, v):
        shows = cmd.verb == "press" and set(cmd.args.get("keys", ())) == {"cmd", "d"}  # cmd: the Windows key
        if shows and self.showed_desktop:
            v = Verdict("deny", DESKTOP_SHOWN)
        verdict = await super().finalize(cmd, v)
        if cmd.verb in ("say", "answer") and verdict.action != "deny":  # in full: the log only gives a length
            print(("@@ANSWER " if cmd.verb == "answer" else "@@SAY ") + json.dumps(redact_value(cmd.args["text"])), flush=True)
        if verdict.action != "deny" and cmd.verb in ("press", "click", "double", "type", "drag"):
            self.showed_desktop = shows
        return verdict


_TaskStore = tasks.TaskStore


def jarvis_prompt() -> None:
    text = prompt._PROMPTS["windows"].replace("You are Freefall,", "You are Jarvis,").replace(
        "press it alone, never in a shortcut.",
        "press it alone, and in no shortcut but win+d. win+d shows the desktop, and a second win+d brings every window "
        "back: press it once. When the screenshot shows the desktop, that step is finished.")
    if address := os.environ.get("JARVIS_ADDRESS"):
        text += f'\n- In say, answer and done text, speak like a calm, courteous assistant and call the user "{address}".'
    text += """
- The user listens to you and may not be looking. say, answer and done text is read aloud: short, natural spoken sentences, never lists, headings, symbols or coordinates, and worded differently each time.
- When you start, first write one say "..." line: what you are about to do and why, in one sentence. Add another only when the plan changes or something unexpected is on the screen.
- When the user asks a question or just talks to you, reply with answer "..." in one to three sentences, then done. Do not click anything for a question.
- Task text comes from speech recognition: a word that makes no sense is probably a similar-sounding app or site name. Take the closest one that fits, and name it in your first say line so the user can correct you. If you cannot tell what is meant, ask with say "..." and stop.
- Never claim what you have not seen. After a click, a typed text or return, end the turn and look at the new screenshot. Write done only when the screenshot shows the result, and say in it what you see. If it did not work, try another way or say so honestly.
"""
    if os.environ.get("JARVIS_EXPLAIN") == "minimal":
        text = text.replace('- When you start, first write one say "..." line: what you are about to do and why, in one sentence. Add another only when the '
                            'plan changes or something unexpected is on the screen.\n', '- Do not explain what you do. Write say "..." only to ask the user something or to report a problem.\n')
    if hints := os.environ.get("JARVIS_HINTS"):
        text += f"- Known names that sound like a word in this task: {hints}.\n"
    prompt._PROMPTS["windows"] = text


def main() -> int:
    safety.SafetyGate = JarvisGate
    tasks.TaskStore = lambda path=None, **kw: _TaskStore(":memory:", **kw)  # no unfinished tasks of earlier runs
    jarvis_prompt()
    safety.terminal_confirm = window_confirm
    safety.KillSwitch = WindowKillSwitch
    focus.make_front_app = make_front_app
    cli.watch_user_input = watch_user_input
    threading.Thread(target=read_window, daemon=True).start()
    return cli.main()


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    os._exit(code or 0)  # the stdin reader may still be blocked in a read
