"""What the speakers are doing: is something playing, and how loud is it set? Media keys too."""

import ctypes
import time
from ctypes import c_float, c_int, c_ulong, c_void_p

from mic import ENUMERATOR, GUID, I_ENUMERATOR, call, ole32, release

I_METER = GUID("C02216F6-8C67-4B5B-9D00-D008E73E0064")
I_VOLUME = GUID("5CDF2C82-841E-4546-9722-0CF74078229A")
PLAY_PAUSE, NEXT, PREVIOUS = 0xB3, 0xB0, 0xB1


def _speakers(kind: GUID, use):
    ole32.CoInitializeEx(None, 0)
    enumerator, device, found = c_void_p(), c_void_p(), c_void_p()
    P = c_void_p
    try:
        if ole32.CoCreateInstance(ctypes.byref(ENUMERATOR), None, 1, ctypes.byref(I_ENUMERATOR), ctypes.byref(enumerator)) < 0:
            raise OSError("Windows audio is not available")
        call(enumerator, 4, (c_int, c_int, P), 0, 0, ctypes.addressof(device))
        call(device, 3, (P, c_ulong, P, P), ctypes.addressof(kind), 1, None, ctypes.addressof(found))
        return use(found)
    finally:
        for obj in (found, device, enumerator):
            release(obj)


def playing(seconds: float = 0.6) -> bool:
    """Does any sound come out of this PC within `seconds`?"""
    def use(meter) -> bool:
        peak, until = c_float(), time.monotonic() + seconds
        while time.monotonic() < until:
            call(meter, 3, (c_void_p,), ctypes.addressof(peak))
            if peak.value > 0.002:
                return True
            time.sleep(0.03)
        return False

    return _speakers(I_METER, use)


def volume(percent: int | None = None, change: int = 0, mute: bool | None = None) -> int:
    """Set, change or mute the volume; gives the volume in percent."""
    def use(control) -> int:
        now = c_float()
        call(control, 9, (c_void_p,), ctypes.addressof(now))
        if mute is not None:
            call(control, 14, (c_int, c_void_p), int(mute), None)
        if percent is not None or change:
            wanted = max(0, min(100, percent if percent is not None else round(now.value * 100) + change))
            call(control, 7, (c_float, c_void_p), wanted / 100, None)
            call(control, 14, (c_int, c_void_p), 0, None)
            return wanted
        return round(now.value * 100)

    return _speakers(I_VOLUME, use)


def key(code: int) -> None:
    ctypes.windll.user32.keybd_event(code, 0, 1, 0)
    ctypes.windll.user32.keybd_event(code, 0, 3, 0)
