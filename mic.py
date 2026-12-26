"""The microphone without the driver's processing.

Laptop audio drivers silence the microphone while the speakers play, and take parts of
your voice with it. Windows can hand out the sound before that ("raw" mode), shared
with other apps. Called directly, through ctypes."""

import ctypes
import threading
import time
import uuid
from ctypes import POINTER, WINFUNCTYPE, byref, c_int, c_long, c_longlong, c_ubyte, c_uint, c_ulong, c_ushort, c_void_p

RATE = 16000
ole32 = ctypes.WinDLL("ole32")
ole32.CoTaskMemFree.argtypes = [c_void_p]


class GUID(ctypes.Structure):
    _fields_ = [("raw", c_ubyte * 16)]

    def __init__(self, text: str):
        super().__init__((c_ubyte * 16)(*uuid.UUID(text).bytes_le))


ENUMERATOR = GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")
I_ENUMERATOR = GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")
I_CLIENT2 = GUID("726778CD-F60A-4EDA-82DE-E47610CD78AA")
I_CAPTURE = GUID("C8ADBD64-E71E-48A0-A4DE-185C395CD317")


class Properties(ctypes.Structure):
    _fields_ = [("size", c_uint), ("offload", c_int), ("category", c_int), ("options", c_int)]


class WaveFormat(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", c_ushort), ("channels", c_ushort), ("rate", c_ulong), ("bytes", c_ulong), ("align", c_ushort),
                ("bits", c_ushort), ("extra", c_ushort)]


def call(obj, index: int, types=(), *args) -> int:
    """Call one method of a COM object by its place in the object's table."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    result = WINFUNCTYPE(c_long, c_void_p, *types)(table[index])(obj, *args)
    if result < 0:
        raise OSError(f"Windows audio error 0x{result & 0xFFFFFFFF:08X}")
    return result


def release(obj) -> None:
    if obj:
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        WINFUNCTYPE(c_ulong, c_void_p)(table[2])(obj)


class RawMic:
    """Like sounddevice's RawInputStream: callback(data, frames, when, status) for each 50 ms, 16 kHz mono."""

    def __init__(self, callback, failed=lambda error: None, chunk: int = RATE // 20):
        self.callback, self.failed, self.chunk = callback, failed, chunk * 2
        self.running, self.error = False, None
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.running = True
        self.thread.start()
        if not self.ready.wait(4):
            self.running = False
            raise OSError("the microphone gave no sound")
        if self.error:
            raise OSError(str(self.error))

    def stop(self) -> None:
        self.running = False
        if threading.current_thread() is not self.thread:
            self.thread.join(2)

    close = stop

    def _run(self) -> None:
        ole32.CoInitializeEx(None, 0)
        enumerator, device, client, capture = c_void_p(), c_void_p(), c_void_p(), c_void_p()
        P = c_void_p
        try:
            if ole32.CoCreateInstance(byref(ENUMERATOR), None, 1, byref(I_ENUMERATOR), byref(enumerator)) < 0:
                raise OSError("Windows audio is not available")
            call(enumerator, 4, (c_int, c_int, P), 1, 0, ctypes.addressof(device))  # the default microphone
            call(device, 3, (P, c_ulong, P, P), ctypes.addressof(I_CLIENT2), 1, None, ctypes.addressof(client))
            wanted = Properties(ctypes.sizeof(Properties), 0, 0, 1)  # 1: raw
            call(client, 16, (P,), ctypes.addressof(wanted))
            wave = WaveFormat(1, 1, RATE, RATE * 2, 2, 16, 0)
            # Shared, and converted by Windows to 16 kHz mono.
            call(client, 3, (c_int, c_ulong, c_longlong, c_longlong, P, P), 0, 0x80000000 | 0x08000000, 2_000_000, 0,
                 ctypes.addressof(wave), None)
            call(client, 14, (P, P), ctypes.addressof(I_CAPTURE), ctypes.addressof(capture))
            call(client, 10)
            waiting, heard_at = bytearray(), time.monotonic()
            size, data, frames, flags = c_uint(), c_void_p(), c_uint(), c_ulong()
            while self.running:
                call(capture, 5, (P,), ctypes.addressof(size))
                while size.value and self.running:
                    call(capture, 3, (P, P, P, P, P), ctypes.addressof(data), ctypes.addressof(frames),
                         ctypes.addressof(flags), None, None)
                    count = frames.value * 2
                    waiting += bytes(count) if flags.value & 2 else ctypes.string_at(data, count)
                    call(capture, 4, (c_uint,), frames.value)
                    call(capture, 5, (P,), ctypes.addressof(size))
                    heard_at = time.monotonic()
                while len(waiting) >= self.chunk:
                    self.ready.set()
                    piece = bytes(waiting[:self.chunk])
                    del waiting[:self.chunk]
                    self.callback(piece, self.chunk // 2, None, None)
                if time.monotonic() - heard_at > 5:
                    raise OSError("the microphone went silent")
                time.sleep(0.01)
            call(client, 11)
        except Exception as error:
            self.error = error
            if self.running and self.ready.is_set():
                self.failed(error)  # it broke while in use, such as when a headset was unplugged
        finally:
            self.running = False
            self.ready.set()
            for obj in (capture, client, device, enumerator):
                release(obj)
            ole32.CoUninitialize()
