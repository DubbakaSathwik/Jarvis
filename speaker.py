"""Jarvis's voice: Kokoro, running on this PC."""

import hashlib
import queue
import re
import threading
import time
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent / "voice-model"
SAVED_DIR = MODEL_DIR / "phrases"
RATE = 24000


def everyday(address: str) -> list[str]:
    """What Jarvis says most, made once and kept as files, so it is spoken at once."""
    sir = f", {address}" if address else ""
    return [
        f"At your service{sir}.", f"Yes{sir}?", f"Right away{sir}.", f"Of course{sir}.", f"Excuse me{sir}.",
        "May I press Enter?", "May I continue?", "May I type that for you?", "May I click there for you?",
        f"Just say yes, or no{sir}.", f"Thank you{sir}.", f"As you wish{sir}.", f"All done{sir}.", f"Stopping{sir}.",
        f"I'm sorry{sir}.", "That did not work.", f"I'll do that next{sir}.", f"I'll be right here{sir}.",
        f"Goodbye for now{sir}.", f"On it{sir}.", f"Very good{sir}.", f"One moment{sir}.", f"Good morning{sir}.", f"Good afternoon{sir}.", f"Good evening{sir}.",
    ]


class Speaker:
    """say() returns at once. The ear is closed while Jarvis speaks, so it never obeys itself."""

    def __init__(self, ear, voice, address=lambda: ""):
        self.ear, self.voice, self.address = ear, voice, address  # voice() -> the Kokoro voice to use
        self.lines: queue.Queue = queue.Queue()
        self.made: dict[tuple[str, str], object] = {}
        self.engine = None
        self.failed: str | None = None
        self.talking = False
        self.lock = threading.Lock()
        self.turn = 0
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, text: str) -> None:
        self.lines.put((self.turn, text))

    def hush(self) -> None:
        """Drop what is being said and what is waiting."""
        self.turn += 1

    def prepare(self) -> None:
        """Make the everyday phrases for the current voice in the background."""
        voice = self.voice()

        def work() -> None:
            for text in everyday(self.address()):
                while self.talking or not self.lines.empty():
                    time.sleep(0.1)
                if voice != self.voice():
                    return
                try:
                    self._make(text, voice)
                except Exception as error:
                    self.failed = str(error) or type(error).__name__
                    return

        threading.Thread(target=work, daemon=True).start()

    def _make(self, text: str, voice: str):
        import numpy as np

        if (voice, text) in self.made:
            return self.made[voice, text]
        file = SAVED_DIR / f"{voice}-{hashlib.sha256(text.encode()).hexdigest()[:16]}.npy" if text in everyday(self.address()) else None
        if file and file.exists():
            try:
                self.made[voice, text] = np.load(file, allow_pickle=False)
                return self.made[voice, text]
            except (OSError, ValueError):
                pass  # damaged: made again below
        with self.lock:
            if self.engine is None:
                import onnxruntime
                from kokoro_onnx import Kokoro

                options = onnxruntime.SessionOptions()
                options.intra_op_num_threads = 6
                options.log_severity_level = 3
                self.engine = Kokoro.from_session(
                    onnxruntime.InferenceSession(
                        str(MODEL_DIR / "kokoro-v1.0.onnx"), options, providers=["CPUExecutionProvider"]),
                    str(MODEL_DIR / "voices-v1.0.bin"))
            sound, _ = self.engine.create(
                text, voice=voice, speed=0.95, lang="en-gb" if voice.startswith("b") else "en-us")
        # A short fade at each end: a cut in the middle of a wave is heard as a click.
        sound = np.asarray(sound, dtype=np.float32).copy()
        fade = min(240, len(sound) // 2)
        sound[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        sound[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
        if file:
            SAVED_DIR.mkdir(exist_ok=True)
            np.save(file, sound, allow_pickle=False)
        if len(self.made) < 200:
            self.made[voice, text] = sound
        return sound

    def _run(self) -> None:
        while True:
            turn, text = self.lines.get()
            if turn != self.turn:
                continue
            self.talking = True
            try:
                self._speak(turn, [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s])
            except Exception as error:
                self.failed = str(error) or type(error).__name__
            finally:
                if self.ear.muted:
                    time.sleep(0.2)
                    self.ear.muted = False
                self.talking = False

    def _speak(self, turn: int, sentences: list[str]) -> None:
        import numpy as np
        import sounddevice

        ready: queue.Queue = queue.Queue(2)

        def make() -> None:  # the next sentence is made while this one plays
            for sentence in sentences:
                try:
                    sound = self._make(sentence, self.voice())
                except Exception as error:
                    self.failed = str(error) or type(error).__name__
                    break
                ready.put(sound)
            ready.put(None)

        threading.Thread(target=make, daemon=True).start()
        first = ready.get()
        if first is None:
            return
        block = 1200
        with sounddevice.OutputStream(samplerate=RATE, channels=1, dtype="float32", latency="high") as out:
            sound = first
            self.ear.muted = True
            while sound is not None:
                for i in range(0, len(sound), block):
                    if turn != self.turn:
                        while sound is not None:
                            sound = ready.get()
                        return
                    out.write(sound[i:i + block].reshape(-1, 1))
                out.write(np.zeros((round(RATE * 0.12), 1), dtype=np.float32))
                sound = ready.get()
