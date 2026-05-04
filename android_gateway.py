import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass


@dataclass
class DialResult:
    connected: bool
    reason: str = ""


def _to_e164_bd(number: str) -> str:
    s = "".join(ch for ch in (number or "").strip() if ch.isdigit() or ch == "+")
    if s.startswith("00"):
        return "+" + s[2:]
    if s.startswith("+"):
        return s
    if s.startswith("0"):
        return "+88" + s
    if s.startswith("88"):
        return "+" + s
    return "+880" + s


class AndroidAdbGateway:
    """
    Outbound dialer using ADB over USB (or wireless ADB).

    What it does:
    - Places outbound calls via `am start -a android.intent.action.CALL`.
    - Detects when the customer picks up by polling `dumpsys telephony.registry`
      for the OFFHOOK state (mCallState=2).
    - Best-effort speakerphone toggle (route call audio to phone speaker so
      a nearby PC mic can hear the customer).
    - Hangs up via KEYCODE_ENDCALL.

    Audio routing is YOUR responsibility:
      Option A — Bluetooth pair phone ↔ PC; set the call audio output to the PC.
      Option B — Speakerphone on the phone + use the PC's mic/speaker physically
                 close to the phone. Lower fidelity but requires no extra setup.
    """

    KEYCODE_ENDCALL = 5
    KEYCODE_SPEAKERPHONE = 164

    def __init__(
        self,
        adb_serial: str | None = None,
        *,
        dial_action: str = "CALL",
        adb_path: str | None = None,
    ):
        self.adb_serial   = (adb_serial or "").strip() or None
        self.dial_action  = dial_action.upper().strip() or "CALL"
        self.adb_path     = self._resolve_adb_path(adb_path)

    # ─────────────────────────────────────────────
    #  ADB plumbing
    # ─────────────────────────────────────────────
    @staticmethod
    def _resolve_adb_path(adb_path: str | None) -> str:
        p = (adb_path or "").strip() or (os.environ.get("ADB_PATH") or "").strip()
        if p:
            return p
        which = shutil.which("adb") or shutil.which("adb.exe")
        return which or "adb"

    def _adb(self, *args: str, timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
        cmd = [self.adb_path]
        if self.adb_serial:
            cmd += ["-s", self.adb_serial]
        cmd += list(args)
        return subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=timeout)

    @classmethod
    def list_devices(cls, adb_path: str | None = None) -> list[tuple[str, str]]:
        """
        Returns [(serial, state), ...] from `adb devices`.
        State is 'device' (ready), 'unauthorized', 'offline', etc.
        """
        path = cls._resolve_adb_path(adb_path)
        res = subprocess.run([path, "devices"], capture_output=True, text=True, check=False, timeout=10)
        out = []
        for line in res.stdout.splitlines()[1:]:
            line = line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                out.append((parts[0], parts[1]))
        return out

    # ─────────────────────────────────────────────
    #  Call lifecycle
    # ─────────────────────────────────────────────
    def dial(self, number: str) -> DialResult:
        to = _to_e164_bd(number)
        action = "android.intent.action.CALL" if self.dial_action == "CALL" else "android.intent.action.DIAL"
        res = self._adb("shell", "am", "start", "-a", action, "-d", f"tel:{to}")
        if res.returncode == 0:
            return DialResult(connected=False, reason="DIAL_COMMAND_SENT")
        return DialResult(connected=False, reason=res.stderr.strip() or "ADB_DIAL_FAILED")

    def call_state(self) -> str:
        """
        Returns one of: 'IDLE', 'RINGING', 'OFFHOOK', 'UNKNOWN'.
        OFFHOOK = call is active (customer answered).
        """
        res = self._adb("shell", "dumpsys", "telephony.registry")
        if res.returncode != 0:
            return "UNKNOWN"
        m = re.search(r"mCallState\s*=\s*(\d)", res.stdout)
        if not m:
            return "UNKNOWN"
        return {"0": "IDLE", "1": "RINGING", "2": "OFFHOOK"}.get(m.group(1), "UNKNOWN")

    def wait_for_connect(self, timeout_s: float = 30.0, poll_s: float = 1.0) -> bool:
        """
        Polls call state until OFFHOOK (answered) or timeout.
        Returns True if the call is connected, False on timeout / IDLE.
        """
        end = time.time() + timeout_s
        while time.time() < end:
            state = self.call_state()
            if state == "OFFHOOK":
                return True
            if state == "IDLE":
                # Customer rejected or call ended before connect
                return False
            time.sleep(poll_s)
        return False

    def enable_speakerphone(self) -> None:
        """
        Best-effort speakerphone toggle. Works on most stock Android via keyevent;
        if your phone ignores it, enable speakerphone manually after the call connects.
        """
        self._adb("shell", "input", "keyevent", str(self.KEYCODE_SPEAKERPHONE))

    def hangup(self) -> None:
        self._adb("shell", "input", "keyevent", str(self.KEYCODE_ENDCALL))
