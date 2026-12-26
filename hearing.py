"""The voiceprint that tells your voice from others, and what training learned about how you speak.

It runs on this PC. The profile keeps numbers and learned words, never a recording."""

import json
import re
import threading
from pathlib import Path

import numpy as np

import voice

HERE = Path(__file__).resolve().parent
PRINT_MODEL = HERE / "voiceprint-model" / "model.onnx"
PROFILE = HERE / "voice-profile.json"
RATE = 16000
COMMON = ["Opera GX", "Microsoft Edge", "Google Chrome", "YouTube", "WhatsApp", "Discord", "Claude", "Gemini", "ChatGPT",
          "Minecraft", "free tier", "API key", "desktop", "end the call", "on hold"]


def _as_float(pcm: bytes) -> np.ndarray:
    return np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16).astype(np.float32) / 32768


# ---------------------------------------------------------------- your voice
_print_lock = threading.Lock()
_printer = None


def voiceprint(pcm: bytes) -> np.ndarray | None:
    """A voice as 256 numbers, or None when there is too little of it."""
    global _printer
    sound = _as_float(pcm)
    # Only the parts with sound: silence would water the voice down.
    frames = sound[: len(sound) // 480 * 480].reshape(-1, 480)
    if not len(frames):
        return None
    loud = np.sqrt((frames ** 2).mean(axis=1))
    spoken = frames[loud > max(0.0015, loud.max() * 0.08)].reshape(-1)
    if len(spoken) < RATE * 0.22:
        return None
    if len(spoken) < RATE * 1.6:  # the model likes more than a second and a half
        spoken = np.tile(spoken, int(np.ceil(RATE * 1.6 / len(spoken))))
    with _print_lock:
        if _printer is None:
            _printer = _make_printer()
        found = _printer(spoken)
    return found / (np.linalg.norm(found) + 1e-9)


def _make_printer():
    import onnxruntime

    session = onnxruntime.InferenceSession(str(PRINT_MODEL), providers=["CPUExecutionProvider"])
    name = session.get_inputs()[0].name
    banks = _mel_banks()
    window = np.hamming(400).astype(np.float32)

    def run(sound: np.ndarray) -> np.ndarray:
        wave = sound * 32768
        count = 1 + (len(wave) - 400) // 160
        frames = np.lib.stride_tricks.as_strided(wave, (count, 400), (wave.strides[0] * 160, wave.strides[0])).copy()
        frames -= frames.mean(axis=1, keepdims=True)
        frames[:, 1:] -= 0.97 * frames[:, :-1].copy()
        frames[:, 0] *= 0.03
        power = np.abs(np.fft.rfft(frames * window, 512)) ** 2
        features = np.log(np.maximum(power[:, :256] @ banks.T, 1.1920929e-07)).astype(np.float32)
        features -= features.mean(axis=0, keepdims=True)
        return session.run(None, {name: features[None]})[0][0]

    return run


def _mel_banks() -> np.ndarray:
    """The 80 Kaldi mel filters (20 Hz to 8 kHz) the voiceprint model was trained with."""
    mel = lambda hz: 1127.0 * np.log(1.0 + hz / 700.0)
    edges = np.linspace(mel(20.0), mel(8000.0), 82)
    bins = mel(np.arange(256) * RATE / 512)
    left, middle, right = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    return np.maximum(0, np.minimum((bins - left) / (middle - left), (right - bins) / (right - middle))).astype(np.float32)


def loudness(pcm: bytes) -> float:
    """How loud the spoken parts are, in dB."""
    sound = _as_float(pcm)
    frames = sound[: len(sound) // 800 * 800].reshape(-1, 800)
    return float(np.percentile(20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-7), 75)) if len(frames) else -90.0


class Profile:
    """What training learned: your voiceprint, how your words are misheard, and how loud you speak."""

    def __init__(self):
        self.prints: list[list[float]] = []
        self.threshold = 0.4
        self.names: list[str] = []  # other spellings of the wake name
        self.words: dict[str, str] = {}  # misheard -> meant
        self.meant: dict[str, str] = {}  # app and site names you corrected yourself
        self.commands: dict[str, str] = {}  # misheard whole phrase -> "end", "hold" or "stop"
        self.score = 0.0
        self.mic = "driver"  # which microphone sound the voiceprint was made from; they cannot be compared
        self.level = 0.0  # how loud you speak, in dB; 0 when not known
        self.load()

    @property
    def trained(self) -> bool:
        return bool(self.prints)

    def load(self) -> None:
        try:
            for key, value in json.loads(PROFILE.read_text("utf-8")).items():
                if hasattr(self, key) and key not in ("trained",):
                    setattr(self, key, value)
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        PROFILE.write_text(json.dumps({k: getattr(self, k) for k in (
            "prints", "threshold", "names", "words", "meant", "commands", "score", "mic", "level")}), "utf-8")

    def forget(self) -> None:
        PROFILE.unlink(missing_ok=True)
        self.prints, self.names, self.words, self.meant, self.commands, self.score = [], [], {}, {}, {}, 0.0

    def likeness(self, pcm: bytes) -> float | None:
        """How much this voice is like yours, about 0 to 1; None when it cannot be told."""
        heard = voiceprint(pcm)
        if heard is None or not self.prints:
            return None
        mine = np.asarray(self.prints, np.float32)
        middle = mine.mean(axis=0)
        # Near your average voice, or near the closest few samples (you do not always sound the same).
        near = np.sort(mine @ heard)[-3:].mean()
        return float(max(near, heard @ (middle / np.linalg.norm(middle))))

    def is_you(self, pcm: bytes) -> bool:
        score = self.likeness(pcm)
        if score is None:
            return not self.trained
        # A single short word carries less of a voice.
        return score >= self.threshold * (0.75 if len(pcm) < RATE * 2 * 2.2 else 1.0)

    def learn(self, clips: list[tuple[str, str, np.ndarray]], name: str, mic: str = "driver", level: float = 0.0) -> None:
        """`clips`: (what you were asked to say, what was heard, the voiceprint)."""
        mine = np.asarray([p for *_, p in clips], np.float32)
        same = mine @ mine.T
        others = [float(np.sort(np.delete(row, i))[-3:].mean()) for i, row in enumerate(same)]
        self.prints = [[round(float(x), 5) for x in row] for row in mine]
        self.threshold = float(np.clip(np.percentile(others, 10) - 0.12, 0.30, 0.55))
        target = "".join(voice.words_of(name))
        names, right, total = set(), 0, 0
        for asked, heard, _ in clips:
            want, got = voice.words_of(asked), voice.words_of(heard)
            total += len(want)
            right += sum(size for *_, size in _same(want, got))
            if want == voice.words_of(name):
                joined = "".join(got)
                if 0 < len(got) <= 2 and joined != target and len(joined) >= 4 and not voice.intent(heard) \
                        and voice.spoken(heard) not in voice.FILLER:
                    names.add(joined)
                continue
            meant = voice.intent(asked)
            if meant in ("end", "hold", "stop") and got and voice.intent(heard) is None and len(got) >= 2:
                self.commands[voice.spoken(heard)] = meant
            self._learn_words(want, got)
        self.names = sorted(names)
        self.mic, self.level = mic, level
        self.score = right / total if total else 0.0
        self.save()

    def _learn_words(self, want: list[str], got: list[str]) -> None:
        """Where a name was heard as something else, remember that. Ordinary words are left alone."""
        known = {tuple(voice.words_of(n)): n for n in COMMON[:12]}
        i = j = 0
        for a, b, size in [*_same(want, got), (len(want), len(got), 0)]:
            meant, heard = tuple(want[i:a]), got[j:b]
            if meant and heard and len(heard) <= 3:
                for words, proper in known.items():
                    if set(meant) <= set(words) and len("".join(heard)) >= 4:
                        self.words[" ".join(heard)] = proper if meant == words else " ".join(
                            w for w in proper.split() if w.lower() in meant)
            i, j = a + size, b + size

    def remember(self, heard: str, meant: str) -> None:
        """You said what you meant: from now on this mishearing is put right."""
        key = " ".join(voice.words_of(heard))
        if len(key) >= 4 and key != " ".join(voice.words_of(meant)) and voice.intent(heard) is None:
            self.meant[key] = meant
            self.save()

    def correct(self, text: str) -> str:
        for heard, meant in self.words.items():
            text = re.sub(rf"\b{re.escape(heard)}\b", lambda _, meant=meant: meant, text, flags=re.I)
        return text


def same_speaker(clips: list) -> list:
    """The clips without the odd ones out: a cough, or someone else speaking up during training."""
    if len(clips) < 4:
        return clips
    mine = np.asarray([p for *_, p in clips], np.float32)
    alike = (mine @ mine.T - np.eye(len(mine))).sum(axis=1) / (len(mine) - 1)
    return [clip for clip, score in zip(clips, alike) if score >= max(0.2, float(np.median(alike)) - 0.25)]


def _same(want: list[str], got: list[str]):
    import difflib

    return [m for m in difflib.SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks() if m.size]
