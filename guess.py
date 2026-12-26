"""What did you mean? Jarvis compares a name it does not know with the names it does, by spelling and by sound."""

import difflib
import re

import voice

SITES = ["YouTube", "WhatsApp", "Discord", "Gemini", "ChatGPT", "Claude", "Google", "Gmail", "Chrome", "Google Chrome", "Microsoft Edge",
         "Opera GX", "Opera", "Instagram", "Facebook", "Netflix", "Spotify", "GitHub", "Reddit", "Amazon", "LinkedIn", "Telegram",
         "Twitter", "Wikipedia", "Flipkart", "Google Maps", "Google Drive", "desktop"]
SURE, MAYBE = 0.82, 0.62
# Ordinary words that recognizers write for these names. Used only where a command names an app.
USUAL = {"what's up": "WhatsApp", "whats up": "WhatsApp", "jimmy": "Gemini", "jiminy": "Gemini", "germany": "Gemini"}
IN_BROWSER = re.compile(r"\b(?:in|on|using|open)\s+(?:(?:the|my)\s+)?((?:[^\W_]+\s+){0,2}[^\W_]+)(?=\s+browser\b)", re.I)
DICTATED = re.compile(r"\b(?:type|write|send|say|tell|message|reply)\b", re.I)
# Where a command names an app or a site. What follows "type" or "send" is your own words and is never changed.
OWN_WORDS = re.compile(r"\b(?:type|write|send|say|tell|message|search|find|play|reply|ask)\b", re.I)
SLOT = re.compile(
    r"\b(?:open(?:\s+up)?(?:\s+me)?|launch|start|switch\s+to|go\s+to|take\s+me\s+to|minimi[sz]e|maximi[sz]e|close|in|on)\s+"
    r"(?:(?:the|my|me|a)\s+)*(.+?)"
    r"(?=\s+(?:browser|app|application|website|site|window|and|then|in|on|for|to|from|please|now)\b|\s*[,.;!?]|\s*$)", re.I)
PLAIN = {"it", "this", "that", "everything", "all", "tab", "window", "windows", "video", "videos", "screen", "browser", "app",
         "file", "folder", "page", "website", "settings", "volume", "left", "right", "top", "bottom", "side", "first", "last"}
CORRECTION = re.compile(r"(?:no\W+)?(?:i\s+(?:said|meant|mean|told\s+you)|it(?:'s|\s+is)\s+called)\s+(?:to\s+)?(.+)", re.I)


def sound(text: str) -> str:
    """Roughly how it sounds: consonants, with letters that are said alike made the same."""
    t = "".join(voice.words_of(text))
    for a, b in (("ph", "f"), ("ght", "t"), ("wh", "w"), ("ck", "k"), ("sch", "sk"), ("ch", "j"), ("sh", "s"), ("th", "t"),
                 ("x", "ks"), ("q", "k"), ("z", "s"), ("v", "w")):
        t = t.replace(a, b)
    t = re.sub(r"c(?=[eiy])", "s", t).replace("c", "k")
    t = re.sub(r"g(?=[eiyk])", "j", t).replace("d", "t").replace("b", "p")
    return re.sub(r"(.)\1+", r"\1", t[:1] + re.sub(r"[aeiouyhw]", "", t[1:]))


def likeness(heard: str, name: str) -> float:
    a, b = "".join(voice.words_of(heard)), "".join(voice.words_of(name))
    if not a or not b:
        return 0.0
    spelled = difflib.SequenceMatcher(None, a, b).ratio()
    x, y = sound(heard), sound(name)
    if min(len(x), len(y)) < 3:
        return spelled
    return max(spelled, 0.5 * spelled + 0.5 * difflib.SequenceMatcher(None, x, y).ratio())


def names_known(apps) -> list[str]:
    return list(dict.fromkeys([*SITES, *(n for n, _ in apps if len(n) < 30 and "uninstall" not in n.lower())]))


def closest(heard: str, names: list[str]) -> list[tuple[float, str]]:
    found = {}
    for name in names:
        short = re.sub(r"\s+(?:browser|app)$", "", name, flags=re.I)
        key = short.lower()
        found[key] = max(found.get(key, (0.0, "")), (likeness(heard, short), short))
    return sorted(found.values(), reverse=True)


def _part(m) -> bool:
    words = voice.words_of(m.group(1))
    return bool(words) and len(words) <= 4 and not set(words) & PLAIN and len("".join(words)) >= 4


def understand(text: str, apps, meant_it=(), learned=None) -> tuple[str, list[tuple[str, str]], tuple[str, str] | None, list[str]]:
    """(text with sure fixes, those fixes, one guess to ask about, names the model may consider)."""
    names = names_known(apps)
    known = [set(voice.words_of(n)) for n in names]
    learned = {**USUAL, **(learned or {})}
    if not DICTATED.search(text):
        text = re.sub(r"\b(?:jimmy|jiminy)(?='?s?\s+(?:api|key|ai|app|model)\b)", "Gemini", text, flags=re.I)
    stop, dictated = OWN_WORDS.search(text), DICTATED.search(text)
    end = stop.start() if stop else len(text)
    places = {m.start(1): m for m in SLOT.finditer(text, 0, end)}
    for m in IN_BROWSER.finditer(text, 0, dictated.start() if dictated else len(text)):
        if m.start(1) >= end:  # "search on Opera JX browser": plainly a browser, although "search" comes first
            places[m.start(1)] = m
    fixes, ask, hints, out, at = [], None, [], [], 0
    for _, m in sorted(places.items()):
        heard = m.group(1)
        if meant := learned.get(" ".join(voice.words_of(heard))):
            out += [text[at:m.start(1)], meant]
            at = m.end(1)
            fixes.append((heard, meant))
            continue
        if not _part(m) or any(set(voice.words_of(heard)) <= k for k in known) or " ".join(voice.words_of(heard)) in meant_it:
            continue
        best = closest(heard, names)[:3]
        (score, name), second = best[0], best[1][0]
        if score >= SURE and score - second >= 0.04:
            out += [text[at:m.start(1)], name]
            at = m.end(1)
            fixes.append((heard, name))
        elif score >= MAYBE:
            hints += [n for s, n in best if s >= MAYBE - 0.1]
            if ask is None and score - second >= 0.06:
                ask = (heard, name)
    return "".join(out) + text[at:], fixes, ask, hints


def corrected(text: str, last: str, apps, doubted: str = "") -> tuple[str, str, str] | None:
    """For "I said Opera GX" after a command: (the command put right, what was heard, what was meant).
    "I told you to open Opera GX" is a command of its own: then nothing is learned from it.
    `doubted`: the word Jarvis was just asking about, which is then the one to replace."""
    m = CORRECTION.fullmatch(text.strip(" .!?"))
    if not m or not last:
        return None
    meant = re.split(r"\s*,?\s+not\s+", m.group(1).strip(" ,."), flags=re.I)[0].strip(" ,.")
    if re.match(r"(?:open|launch|start|close|switch|minimi[sz]e|maximi[sz]e|show|play|search|go)\b", meant, re.I):
        return meant, "", ""
    meant = re.sub(r"\s+(?:browser|app)$", "", meant, flags=re.I)
    want = voice.words_of(meant)
    if not want or len(want) > 4 or f" {' '.join(want)} " in f" {' '.join(voice.words_of(last))} ":
        return None
    if doubted and doubted in last:
        alike = likeness(doubted, meant) >= 0.5  # else you changed your mind, which is nothing to learn
        return last.replace(doubted, meant, 1), doubted if alike else "", meant if alike else ""
    spans = list(re.finditer(r"[^\W_]+(?:['’][^\W_]+)*", last))
    best = (0.0, 0, 0)
    for n in range(max(1, len(want) - 1), len(want) + 2):
        for i in range(len(spans) - n + 1):
            a, b = spans[i].start(), spans[i + n - 1].end()
            if not set(voice.words_of(last[a:b])) <= set(want):
                best = max(best, (likeness(last[a:b], meant), a, b))
    score, a, b = best
    return (last[:a] + meant + last[b:], last[a:b], meant) if score >= 0.5 else None
