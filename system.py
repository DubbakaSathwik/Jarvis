"""How this PC is doing: read in the background, shown at the bottom of the Jarvis window."""

import json
import os
import subprocess
import threading
import time

import psutil

HIDDEN = subprocess.CREATE_NO_WINDOW


class Health(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.cpu = self.memory = self.disk = 0.0
        self.gpu: float | None = None
        self.free_gb = 0.0
        self.battery = ""
        self.protected: bool | None = None  # None: not known yet
        self.protection = "Checking Windows Security…"
        self.heaviest = ""
        self._cpu: list[float] = []
        self.start()

    def run(self) -> None:
        psutil.cpu_percent()
        turn = 0
        threading.Thread(target=self._security, daemon=True).start()
        while True:
            time.sleep(1.5)
            try:
                self.cpu = psutil.cpu_percent()
                self._cpu = (self._cpu + [self.cpu])[-10:]
                self.memory = psutil.virtual_memory().percent
                if turn % 20 == 0:
                    disk = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
                    self.disk, self.free_gb = disk.percent, disk.free / 1e9
                if turn % 6 == 0:
                    battery = psutil.sensors_battery()
                    plugged = battery is None or battery.power_plugged
                    self.battery = "" if battery is None else f"Battery {battery.percent:.0f}%" + (" charging" if plugged else "")
                    self.gpu = self._gpu() if plugged else None  # asking wakes the graphics card, so not on battery
                if self.memory >= 90 and (turn % 20 == 0 or not self.heaviest):
                    self.heaviest = self._heaviest()  # slow, so only when it matters
            except Exception:
                pass
            turn += 1

    @staticmethod
    def _gpu() -> float | None:
        try:
            done = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                                  capture_output=True, text=True, timeout=5, creationflags=HIDDEN)
            return float(done.stdout.split()[0])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return None

    @staticmethod
    def _heaviest() -> str:
        used: dict[str, int] = {}
        for process in psutil.process_iter(["name", "memory_info"]):
            info = process.info
            if info["memory_info"] and info["name"]:
                used[info["name"]] = used.get(info["name"], 0) + info["memory_info"].rss
        name = max(used, key=used.get)
        return f"{name.removesuffix('.exe')} uses the most memory ({used[name] / 1e9:.1f} GB)"

    def _security(self) -> None:
        """The antivirus Windows Security has registered: Defender, or another one that replaced it."""
        script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; ConvertTo-Json -Compress @(Get-CimInstance "
                  "-Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | Select-Object displayName,productState)")
        while True:
            try:
                done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, timeout=40,
                                      creationflags=HIDDEN)
                products = json.loads(done.stdout.decode("utf-8"))
                on = [p for p in products if p["productState"] & 0xF000 == 0x1000]
                current = [p for p in on if not p["productState"] & 0xF0]
                self.protected = bool(current)
                self.protection = (f"Protected by {current[0]['displayName']}" if current else
                                   f"{on[0]['displayName']} needs an update" if on else "No antivirus is on")
            except Exception:
                self.protected, self.protection = None, "Antivirus could not be checked"
            time.sleep(300)

    def summary(self) -> tuple[bool, str]:
        """(running well, one short sentence)."""
        cpu = sum(self._cpu) / len(self._cpu) if self._cpu else 0
        if self.memory >= 90:
            return False, f"Memory is nearly full. {self.heaviest}"
        if cpu >= 85:
            return False, "The processor is very busy"
        if self.disk >= 92:
            return False, f"Only {self.free_gb:.0f} GB of disk space left"
        return True, "Running smoothly"
