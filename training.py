"""Voice training: you read a few sentences, and Jarvis learns your voice and how you say things."""

import difflib
import random

import customtkinter as ctk

import hearing
import voice

BG, PANEL, RAISED, LINE = "#0a0a0a", "#131313", "#1e1e1e", "#2b2b2b"
INK, SOFT, MUTED, GREEN = "#ffffff", "#c9c9c9", "#858585", "#1fa463"
FONT, BOLD = "Segoe UI", "Segoe UI Semibold"
# Every one of the names Jarvis has misheard is in here, in the kind of sentence you would use it in.
SENTENCES = [
    "Open the Opera GX browser and play Minecraft videos on YouTube.",
    "Minimize Claude and show me the desktop.",
    "How many API calls can a Gemini API key take per day?",
    "Open WhatsApp and Discord for me.",
    "Pause the video and increase the volume to sixty percent.",
    "I am on the free tier, so tell me my limits.",
    "Open Microsoft Edge and search for today's weather.",
    "Switch to Google Chrome and open a new tab.",
    "Close this window and take me back to the desktop.",
    "Ask ChatGPT and Claude the same question.",
    "Play the first video you can see on the screen.",
    "What is running on my laptop right now?",
]
HOW_MANY = 7
SHORT = ["End the call.", "Hold the call.", "Yes, go ahead.", "No, do not do it."]


class TrainingWindow(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app, fg_color=BG)
        self.app = app
        self.lines = [f"{app.name}."] * 3 + random.sample(SENTENCES, HOW_MANY) + SHORT + [f"{app.name}, open the calculator."]
        self.step, self.tries = 0, 0
        self.clips: list[tuple[str, str, object]] = []
        self.levels: list[float] = []
        self.before = app.line
        self.running = False
        self.title("Jarvis voice training")
        self.minsize(460, 420)
        app.fit(self, 600, 470)
        self.protocol("WM_DELETE_WINDOW", self.close)

        self.count = ctk.CTkLabel(self, text="", font=(FONT, 13), text_color=MUTED)
        self.count.pack(pady=(26, 6))
        self.bar = ctk.CTkProgressBar(self, height=4, corner_radius=2, progress_color=INK, fg_color=LINE)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=60)
        card = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=20)
        card.pack(fill="both", expand=True, padx=30, pady=22)
        self.line = ctk.CTkLabel(card, text="", font=(BOLD, 24), text_color=INK, wraplength=460)
        self.line.pack(expand=True, padx=20, pady=(20, 4))
        self.level = ctk.CTkProgressBar(card, height=6, corner_radius=3, progress_color=GREEN, fg_color=RAISED, width=220)
        self.level.set(0)
        self.level.pack(pady=(4, 8))
        self.note = ctk.CTkLabel(card, text="", font=(FONT, 13), text_color=SOFT, wraplength=460)
        self.note.pack(pady=(0, 20), padx=20)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(pady=(0, 22))
        self.main = ctk.CTkButton(row, text="Start", width=150, height=42, corner_radius=21, font=(BOLD, 14), fg_color=INK,
                                  hover_color=SOFT, text_color=BG, command=self.start)
        self.main.pack(side="left", padx=6)
        self.skip = ctk.CTkButton(row, text="Skip this one", width=130, height=42, corner_radius=21, font=(FONT, 13),
                                  fg_color=RAISED, hover_color=LINE, text_color=INK, command=self.next_line)
        self.count.configure(text="About two minutes")
        self.line.configure(text="Teach me your voice")
        self.note.configure(text="Read each sentence out loud, the way you normally talk to me. Sit where you usually sit, and "
                                 "do it alone in a quiet room.\nI keep what I learn on this PC, not the recordings.")
        self.after(250, lambda: self.winfo_exists() and (self.lift(), self.focus_force()))

    def start(self) -> None:
        if self.app.process:
            self.note.configure(text="A task is running. Please let it finish first.")
            return
        if not self.app._open_ear():
            return
        self.app.speaker.hush()
        self.app._set_line("standby")
        self.app.ear.divert = self.record
        self.app.ear.segmenter.least = -52.0
        self.mic = self.app.ear.kind
        self.running = True
        self.main.pack_forget()
        self.skip.pack(side="left", padx=6)
        self.show()
        self._meter()

    def _meter(self) -> None:
        if self.running and self.winfo_exists():
            self.level.set(max(0.0, min(1.0, (self.app.ear.segmenter.level + 55) / 40)))
            self.after(60, self._meter)

    def show(self) -> None:
        self.count.configure(text=f"{self.step + 1} of {len(self.lines)}")
        self.bar.set(self.step / len(self.lines))
        self.line.configure(text=self.lines[self.step])
        self.note.configure(text="Say it now", text_color=SOFT)

    def record(self, pcm: bytes) -> None:
        """One sentence, on the recognizer's thread."""
        text = voice.transcribe(pcm, *self.app.hearing_options())
        self.app.post(self.got, text, hearing.voiceprint(pcm), hearing.loudness(pcm))

    def got(self, text: str, print_, level: float = 0.0) -> None:
        if not self.running or not self.winfo_exists():
            return
        asked = self.lines[self.step]
        want, heard = " ".join(voice.words_of(asked)), " ".join(voice.words_of(text))
        alike = difflib.SequenceMatcher(None, want, heard).ratio()
        # A one-word line may be heard as nearly anything, and that is just what there is to learn.
        needed = 0.3 if len(want.split()) <= 3 else 0.5
        if print_ is None or not heard or alike < needed:
            self.tries += 1
            if self.tries >= 3:
                self.next_line()
            else:
                self.note.configure(text=f"I heard \"{text or 'nothing clear'}\". Once more, please.", text_color=SOFT)
            return
        self.clips.append((asked, text, print_))
        self.levels.append(level)
        self.next_line()

    def next_line(self) -> None:
        self.step, self.tries = self.step + 1, 0
        if self.step < len(self.lines):
            self.show()
        else:
            self.finish()

    def finish(self) -> None:
        self._release()
        self.skip.pack_forget()
        self.bar.set(1)
        self.main.configure(text="Done", command=self.close)
        clips = hearing.same_speaker(self.clips)
        if len(clips) < 8:
            self.count.configure(text="Not enough to learn from")
            self.line.configure(text="Let's try that again")
            self.note.configure(text=f"I could only use {len(clips)} of {len(self.lines)} recordings. Move closer to the "
                                     "microphone, or go somewhere quieter.")
            self.main.configure(text="Close")
        else:
            self.app.profile.learn(clips, self.app.name, self.mic, sorted(self.levels)[len(self.levels) // 2])
            self.app.tune_ear()
            self.count.configure(text="Finished")
            self.line.configure(text="I know your voice now")
            self.note.configure(text=f"I understood {self.app.profile.score:.0%} of your words before any corrections.")
            self.app.reply(f"I know your voice now{self.app.sir}.", INK)
        self.main.pack(side="left", padx=6)

    def _release(self) -> None:
        if self.running:
            self.running = False
            self.app.ear.divert = None
            self.app.tune_ear()
            self.level.set(0)
            if self.before == "off":
                self.app.line_off()
            else:
                self.app._set_line(self.before)

    def close(self) -> None:
        self._release()
        self.destroy()
