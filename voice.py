"""Listening, understanding and speaking for the Jarvis window. Everything here runs on this PC."""

import collections
import difflib
import json
import queue
import re
import subprocess
import threading
import time

RATE = 16000
CHUNK_S = 0.05
OPENERS = {"hey", "ok", "okay", "hi", "hello", "so", "and", "um", "uh"}


# ---------------------------------------------------------------- understanding
# How recognizers tend to write a name they misheard, beyond near spellings.
SOUNDS_LIKE = {"jarvis": {"charvis", "chavis", "jarvi", "jarv", "jarbis", "jobis", "jarviss", "jarvice"}}


def words_of(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:['’][^\W_]+)*", text.lower())


def strip_name(text: str, name: str, also=()) -> str | None:
    """What follows the name when `text` starts with it ("" for the name alone),
    else None. Speech recognition often splits or misspells a name ("free fall",
    "Firefall"), so a close match counts."""
    target = "".join(words_of(name))
    if not target:
        return None
    spans = list(re.finditer(r"[^\W_]+(?:['’][^\W_]+)*", text))
    needed = 0.8 if len(target) >= 6 else 0.9
    best = (0.0, 0)
    for first in range(min(2, len(spans))):
        if first and spans[0].group().lower() not in OPENERS:
            break
        for last in range(first, min(first + 3, len(spans))):
            heard = "".join(s.group().lower() for s in spans[first:last + 1])
            score = 1.0 if heard in also or heard in SOUNDS_LIKE.get(target, ()) else difflib.SequenceMatcher(None, heard, target).ratio()
            if score > best[0]:
                best = (score, spans[last].end())
    if best[0] < needed:
        return None
    return text[best[1]:].strip(" \t,.;:!?-–—…")


YES = {
    "yes", "yeah", "yep", "yes yes", "ok", "okay", "sure", "continue", "go on", "go ahead", "go on with it",
    "go ahead with it", "go with it", "go for it", "continue with it", "carry on", "proceed", "do it", "allow",
    "allow it", "approve", "approved", "confirm", "keep going", "yes continue", "yes go ahead", "yes go on",
    "yes do it", "yes allow", "yes allow it", "yes proceed", "ok continue", "okay continue", "ok go ahead",
    "okay go ahead", "you can continue", "you can go on", "you can proceed", "yes you can", "you may", "yes you may",
}
NO = {
    "no", "nope", "no no", "don't", "do not", "don't do it", "do not do it", "no don't", "no don't do it", "deny",
    "deny it", "skip", "skip it", "reject", "reject it", "don't continue", "do not continue", "don't allow",
    "don't allow it", "do not allow", "no thanks", "no thank you",
}
STOP = {
    "stop", "stop it", "stop stop", "stop that", "stop this", "stop everything", "stop the task", "abort", "halt",
    "cancel", "cancel it", "cancel that", "stap", "stub", "stopped", "stop please", "cancel everything", "cancel the task", "wait stop", "no stop",
}
HOLD = {"hold", "hold on", "hold it", "hold the call", "on hold", "pause", "pause the call", "wait", "hold please", "hole", "whole", "holt"}
# "and call" and "and Cole" are how a recognizer often writes a quick "end call".
END = {
    "end call", "end the call", "end this call", "and call", "and the call", "ended call", "end calls", "in call", "and cole", "end cole", "and coal", "end coal", "and kohl", "hang up", "hang up the call",
    "end of the call", "end of call", "end a call", "end my call", "ending the call", "ended the call", "end the calls", "end the car",
    "under call", "under the call", "and they call", "in the call", "and the cold", "end the cold", "and the cole", "and a call",
    "disconnect", "disconnect the call", "cut the call",
    "goodbye", "good bye", "bye", "bye bye", "go to sleep", "stop listening", "that's all", "that is all",
}
RESUME = {"resume", "resume the call", "resume call", "i'm back", "i am back", "wake up", "unhold", "back", "continue"}
FILLER = {"", "um", "uh", "uhm", "hmm", "mm", "mhm", "mm hmm", "ah", "oh", "you", "the", "so", "thank you", "thanks"}


def spoken(text: str) -> str:
    return " ".join(w.replace("’", "'") for w in words_of(text) if w not in ("please", "now"))


def intent(text: str) -> str | None:
    """"yes", "no", "stop", "hold" or "end", only when that is all that was said."""
    said = spoken(text)
    for kind, phrases in (("end", END), ("stop", STOP), ("hold", HOLD), ("no", NO), ("yes", YES)):
        if said in phrases:
            return kind
    return None


def refuses(text: str) -> bool:
    """Does an answer to a question start like a no? "Now" and "know" do not count,
    although a quick "no" is sometimes written so: Jarvis asks again instead."""
    words = words_of(text.replace("’", "'"))
    return bool(words) and (words[0] in {"no", "nope", "nah", "don't", "dont", "never"} or words[:2] == ["do", "not"])


def installed_apps() -> list[tuple[str, str]]:
    """(name, app id) of the Start menu's apps."""
    script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
              "ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name,AppID)")
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=30,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    return [(a["Name"], a["AppID"]) for a in json.loads(done.stdout.decode("utf-8")) if a.get("AppID")]


def app_to_open(text: str, apps: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The installed app "open X" names, when the whole request is that and one app clearly fits."""
    match = re.fullmatch(
        r"(?:please\s+)?(?:open|launch|start)\s+(?:up\s+)?(?:the\s+|my\s+)?(.+?)(?:\s+app(?:lication)?)?(?:\s+please)?",
        text.strip(" .!?,"), re.I)
    if not match:
        return None
    asked = words_of(match.group(1))
    if not asked:
        return None
    apps = [a for a in apps if "uninstall" not in a[0].lower()]
    exact = [a for a in apps if words_of(a[0]) == asked]
    if exact:
        return exact[0]
    near = sorted((len(words_of(n)) - len(asked), n, i) for n, i in apps if set(asked) <= set(words_of(n)))
    if near and near[0][0] <= 2 and (len(near) == 1 or near[1][0] > near[0][0]):
        return near[0][1], near[0][2]
    return None


def open_app(app_id: str) -> None:
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])


# ---------------------------------------------------------------- listening
class Segmenter:
    """Cuts a stream of 50 ms chunks into spoken sentences."""

    QUIET_S, MAX_S, MIN_SPEECH_S, BEFORE_S = 0.9, 25.0, 0.2, 0.4

    def __init__(self, sentence):
        from freefall.audio.vad import rms_dbfs

        self.rms, self.sentence = rms_dbfs, sentence
        self.floor, self.level = -45.0, -90.0
        self.least = -52.0  # quieter than this is not you; training sets it from how loud you speak
        self.reset()

    def reset(self) -> None:
        self.before = collections.deque(maxlen=round(self.BEFORE_S / CHUNK_S))
        self.chunks: list[bytes] = []
        self.speech = self.quiet = 0
        self.began = 0.0

    @property
    def speaking(self) -> bool:
        return bool(self.chunks)

    def feed(self, pcm: bytes, now: float) -> None:
        self.level = level = self.rms(pcm)
        # Follows the room's noise: down at once, up slowly, and slower still during speech.
        self.floor = min(level, self.floor + (0.02 if self.chunks else 0.1))
        loud = level > max(self.least, self.floor + 9)
        if not self.chunks:
            self.before.append(pcm)
            if not loud:
                return
            self.chunks, self.began = list(self.before), now
            self.speech, self.quiet = 1, 0
            return
        self.chunks.append(pcm)
        self.speech += loud
        self.quiet = 0 if loud else self.quiet + 1
        if self.quiet * CHUNK_S >= self.QUIET_S or len(self.chunks) * CHUNK_S >= self.MAX_S:
            chunks, began, speech = self.chunks, self.began, self.speech
            self.reset()
            if speech * CHUNK_S >= self.MIN_SPEECH_S:
                self.sentence(began, b"".join(chunks))


class Ear:
    """The microphone, and the recognizer that turns each sentence into text.

    heard(text, began, pcm) and failed(message) are called on a background thread.
    Sound is kept in memory only until its words are known, and never saved."""

    def __init__(self, heard, failed, options):
        self.heard, self.failed, self.options = heard, failed, options  # options() -> (model, language)
        self.sentences: queue.Queue = queue.Queue()
        self.segmenter = Segmenter(lambda began, pcm: self.sentences.put((began, pcm)))
        self.stream = None
        self.kind = ""  # "raw", or "driver" when Windows only offers the processed sound
        self.muted = False
        self.working = False
        self.divert = None  # while training: gets each sentence's sound instead
        threading.Thread(target=self._recognize, daemon=True).start()

    @property
    def on(self) -> bool:
        return self.stream is not None

    @property
    def busy(self) -> bool:
        """Someone is speaking, or their words are still being worked out."""
        return self.segmenter.speaking or self.working or not self.sentences.empty()

    def start(self) -> None:
        if self.stream:
            return
        from mic import RawMic

        self.segmenter.reset()
        try:
            stream, kind = RawMic(self._chunk, self._lost), "raw"
            stream.start()
        except OSError:
            import sounddevice

            stream, kind = sounddevice.RawInputStream(
                samplerate=RATE, channels=1, dtype="int16", blocksize=int(RATE * CHUNK_S), callback=self._chunk), "driver"
            stream.start()
        self.stream, self.kind = stream, kind

    def _lost(self, error) -> None:
        """The microphone went away while in use, such as a headset that was unplugged: open what is there now."""
        def again() -> None:
            if self.stream is None:
                return
            self.stream = None
            time.sleep(1)
            try:
                self.start()
            except Exception as problem:
                self.failed(f"the microphone stopped ({problem})")

        threading.Thread(target=again, daemon=True).start()

    def stop(self) -> None:
        stream, self.stream = self.stream, None
        if stream:
            stream.stop()
            stream.close()
        self.segmenter.reset()

    def _chunk(self, data, frames, when, status) -> None:
        if self.muted:
            if self.segmenter.speaking or self.segmenter.before:
                self.segmenter.reset()
            return
        self.segmenter.feed(bytes(data), time.monotonic())

    def _recognize(self) -> None:
        while True:
            began, pcm = self.sentences.get()
            self.working = True
            try:
                if self.divert:
                    self.divert(pcm)
                elif text := transcribe(pcm, *self.options()):
                    self.heard(text, began, pcm)
            except Exception as error:
                self.failed(str(error) or type(error).__name__)
            finally:
                self.working = False


def louder(pcm: bytes) -> bytes:
    """The unprocessed microphone is quiet; the recognizer expects a normal level."""
    import numpy as np

    sound = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32)
    peak = float(np.abs(sound).max()) if len(sound) else 0.0
    return (sound * min(20.0, max(1.0, 20000 / max(peak, 1.0)))).astype(np.int16).tobytes()


def transcribe(pcm: bytes, model: str, language: str) -> str:
    from freefall.audio import local_speech
    from freefall.audio.utterance import clean_transcript, heard_speech

    pcm = louder(pcm)
    if not heard_speech(pcm, RATE):
        return ""
    return clean_transcript(local_speech._run(model, pcm, RATE, "" if language == "auto" else language))
