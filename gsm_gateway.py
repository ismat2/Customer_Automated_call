import re
import time
from dataclasses import dataclass


@dataclass
class DialResult:
    connected: bool
    reason: str = ""


def normalize_bd_number(number: str) -> str:
    """
    GSM modems often expect digits with optional international prefix like:
      +8801xxxx -> 008801xxxx
      0167xxxx  -> 00880167xxxx
    """
    s = "".join(ch for ch in (number or "").strip() if ch.isdigit() or ch == "+")
    if s.startswith("+"):
        # +880... -> 00880...
        return "00" + s[1:]
    if s.startswith("00"):
        return s
    if s.startswith("0"):
        # 0xxxxxxxx -> 00 + 88 + rest
        return "00" + "88" + s[1:]
    # already looks like country code without +
    if s.startswith("88"):
        return "00" + s
    return "00" + "88" + s


class GsmModemGateway:
    def __init__(self, port: str, baudrate: int = 115200, timeout_s: float = 8.0):
        self.port = port
        self.baudrate = baudrate
        self.timeout_s = timeout_s

    def _open(self):
        import serial  # pyserial

        # timeout controls readline behavior; we also stop via our own timeout.
        return serial.Serial(self.port, self.baudrate, timeout=0.5)

    def _wait_for_any(self, ser, patterns: list[str], overall_timeout_s: float) -> str:
        end = time.time() + overall_timeout_s
        buf = ""
        while time.time() < end:
            line = ser.readline()
            if not line:
                continue
            try:
                txt = line.decode(errors="ignore")
            except Exception:
                txt = str(line)
            if not txt:
                continue
            buf += txt
            upper = buf.upper()
            for p in patterns:
                if p in upper:
                    return p
        return ""

    def dial(self, number: str) -> DialResult:
        """
        Places an outbound GSM voice call using AT commands.
        Note: you still must route call audio to/from your PC for the AI to work.
        """
        import serial  # noqa: F401

        dial_number = normalize_bd_number(number)
        with self._open() as ser:
            # basic sync
            ser.reset_input_buffer()
            ser.write(b"AT\r")
            _ = self._wait_for_any(ser, ["OK", "ERROR"], overall_timeout_s=2.0)

            # Some modems want CMER/CLIP settings; keep it minimal.
            ser.reset_input_buffer()
            cmd = f"ATD{dial_number};\r".encode("ascii", errors="ignore")
            ser.write(cmd)

            # Wait for connect or failure.
            outcome = self._wait_for_any(
                ser,
                patterns=["CONNECT", "RING", "NO CARRIER", "BUSY", "NO DIALTONE", "ERROR"],
                overall_timeout_s=self.timeout_s,
            )

            if outcome == "CONNECT":
                return DialResult(connected=True, reason="CONNECT")
            # We treat RING as "not yet connected" but we still return connected=False.
            if outcome in {"RING", ""}:
                return DialResult(connected=False, reason=outcome or "TIMEOUT")
            return DialResult(connected=False, reason=outcome)

    def hangup(self) -> None:
        with self._open() as ser:
            ser.write(b"ATH\r")
            # best-effort; no need to block long
            _ = self._wait_for_any(ser, ["OK", "ERROR"], overall_timeout_s=1.0)

