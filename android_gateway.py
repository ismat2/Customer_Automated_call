import subprocess
import os
import shutil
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
    Outbound dialer using ADB.

    Notes:
    - Some phones show a confirmation dialog for CALL intents; first-time setup may require
      granting the "Make calls" permission and allowing "DIAL" vs "CALL".
    - This module only places/hangs up calls; audio routing is handled by your PC audio devices.
    """

    def __init__(
        self,
        adb_serial: str | None = None,
        *,
        dial_action: str = "CALL",
        adb_path: str | None = None,
    ):
        self.adb_serial = (adb_serial or "").strip() or None
        self.dial_action = dial_action.upper().strip() or "CALL"
        self.adb_path = self._resolve_adb_path(adb_path)

    @staticmethod
    def _resolve_adb_path(adb_path: str | None) -> str:
        # Priority:
        # 1) explicit param
        # 2) env var ADB_PATH
        # 3) adb on PATH
        p = (adb_path or "").strip() or (os.environ.get("ADB_PATH") or "").strip()
        if p:
            return p
        which = shutil.which("adb") or shutil.which("adb.exe")
        if which:
            return which
        # Fall back to bare name; subprocess will raise a clear FileNotFoundError.
        return "adb"

    def _adb(self, *args: str) -> subprocess.CompletedProcess[str]:
        cmd = [self.adb_path]
        if self.adb_serial:
            cmd += ["-s", self.adb_serial]
        cmd += list(args)
        return subprocess.run(cmd, capture_output=True, text=True, check=False)

    def dial(self, number: str) -> DialResult:
        to = _to_e164_bd(number)

        # Some devices show a confirmation dialog for CALL intents.
        # If that happens, use DIAL action (it opens dialer; user must press Call once).
        action = "android.intent.action.CALL" if self.dial_action == "CALL" else "android.intent.action.DIAL"
        intent_cmd = ("am", "start", "-a", action, "-d", f"tel:{to}")

        res = self._adb("shell", *intent_cmd)
        if res.returncode == 0:
            return DialResult(connected=False, reason="DIAL_COMMAND_SENT")
        return DialResult(connected=False, reason=res.stderr.strip() or "ADB_DIAL_FAILED")

    def hangup(self) -> None:
        # End call key event (best-effort).
        # KEYCODE_ENDCALL = 5
        self._adb("shell", "input", "keyevent", "5")

