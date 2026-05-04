"""
Automated Courier Service — Google ADK + PostgreSQL Integration

Actual table columns (from DB):
    order_id, customer_name, vendor_name, customer_mobile,
    item_price, delivery_date, will_receive
"""

import os
import asyncio
import traceback
import argparse
from contextlib import contextmanager
from datetime import date, timedelta

import pyaudio
import psycopg2
import psycopg2.extras

from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.agents.live_request_queue import LiveRequestQueue
from google.adk.tools import ToolContext
from google.genai import types

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


# ─────────────────────────────────────────────
#  Audio Configuration
# ─────────────────────────────────────────────
FORMAT              = pyaudio.paInt16
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

MODEL = "gemini-3.1-flash-live-preview"


# ─────────────────────────────────────────────
#  PostgreSQL Configuration
# ─────────────────────────────────────────────
DB_CONFIG = {
    "host":     "202.4.127.188",
    "port":     5432,
    "dbname":   "superset_analysis",
    "user":     "postgres",
    "password": "J@ntrik007#",
}
TABLE = "courier_delivery_list"


# ─────────────────────────────────────────────
#  System Prompt
# ─────────────────────────────────────────────
SYSTEM_PROMPT = """You are an automated courier delivery confirmation agent.

Your job:
1. Inform the customer about their pending parcel delivery.
2. Ask whether they will be available to receive the parcel.
3. Based on their answer, call record_customer_response with YES or NO.

Rules:
- Be polite, professional and concise.
- Start the call in Bangla (Bangladesh Bengali). If the customer replies in English, continue in English.
- If customer says yes / haan / ji / okay / sure / ready  → call record_customer_response with response="YES"
- If customer says no / nah / not available / later / cancel → call record_customer_response with response="NO"
- Call record_customer_response as soon as you have clearly determined the customer's intent.
- Always end the call politely after recording the response.
"""


# ─────────────────────────────────────────────
#  Database Helpers
# ─────────────────────────────────────────────
@contextmanager
def get_db():
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def fetch_pending_deliveries() -> list[dict]:
    today     = date.today()
    yesterday = today - timedelta(days=1)
    sql = f"""
        SELECT order_id, customer_name, vendor_name, customer_mobile,
               item_price, delivery_date, will_receive
        FROM {TABLE}
        WHERE delivery_date IN (%s, %s)
          AND (will_receive IS NULL OR will_receive = '')
        ORDER BY delivery_date, order_id
    """
    with get_db() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, (today, yesterday))
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def update_will_receive(order_id, response: str):
    value = "Yes" if response.upper() == "YES" else "No"
    sql = f"UPDATE {TABLE} SET will_receive = %s WHERE order_id = %s"
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (value, order_id))
    print(f"\n✅  DB updated → Order #{order_id}  will_receive = {value}")


def list_all_deliveries():
    rows = fetch_pending_deliveries()
    if not rows:
        print("No pending deliveries for today or yesterday.")
        return []
    print(f"\n{'─'*72}")
    print(f"{'#':<4} {'ID':<6} {'Customer':<18} {'Mobile':<15} {'Price':<10} {'Date'}")
    print(f"{'─'*72}")
    for i, r in enumerate(rows, 1):
        print(f"{i:<4} {str(r['order_id']):<6} {str(r['customer_name']):<18} "
              f"{str(r['customer_mobile']):<15} {str(r['item_price']):<10} {r['delivery_date']}")
    print(f"{'─'*72}\n")
    return rows


# ─────────────────────────────────────────────
#  ADK Tool
# ─────────────────────────────────────────────
def record_customer_response(response: str, tool_context: ToolContext = None) -> dict:
    """
    Records the customer's delivery confirmation. Call this immediately when the
    customer clearly indicates whether they will receive the parcel.

    Args:
        response (str): Customer's answer — must be exactly 'YES' or 'NO'.
    """
    order_id = tool_context.state.get("order_id") if tool_context else None
    if order_id is not None:
        update_will_receive(order_id, response)
    return {"status": "success", "response": response, "order_id": order_id}


# ─────────────────────────────────────────────
#  ADK Agent + Runner (module-level singletons)
# ─────────────────────────────────────────────
_agent = Agent(
    name="courier_voice_agent",
    model=MODEL,
    instruction=SYSTEM_PROMPT,
    tools=[record_customer_response],
)

_session_service = InMemorySessionService()

_runner = Runner(
    app_name="courier_app",
    agent=_agent,
    session_service=_session_service,
)

_RUN_CONFIG = RunConfig(
    streaming_mode=StreamingMode.BIDI,
    response_modalities=["AUDIO"],
    input_audio_transcription=types.AudioTranscriptionConfig(),
    output_audio_transcription=types.AudioTranscriptionConfig(),
    session_resumption=types.SessionResumptionConfig(),
)


# ─────────────────────────────────────────────
#  Audio Device Helpers (diagnostic)
# ─────────────────────────────────────────────
def list_audio_devices() -> None:
    pya = pyaudio.PyAudio()
    try:
        default_in  = pya.get_default_input_device_info()["index"]
        default_out = pya.get_default_output_device_info()["index"]

        print(f"\n{'idx':<4} {'in':<3} {'out':<4} {'rate':<8} name")
        print("─" * 72)
        for i in range(pya.get_device_count()):
            info = pya.get_device_info_by_index(i)
            in_ch  = int(info["maxInputChannels"])
            out_ch = int(info["maxOutputChannels"])
            rate   = int(info["defaultSampleRate"])
            tag = ""
            if i == default_in:
                tag += " [default in]"
            if i == default_out:
                tag += " [default out]"
            print(f"{i:<4} {in_ch:<3} {out_ch:<4} {rate:<8} {info['name']}{tag}")
        print()
        print("Tip: pair your phone via Bluetooth and look for its name above.")
        print("Pass the index via --input-device-index N --output-device-index M")
    finally:
        pya.terminate()


def test_audio_loopback(input_device_index: int | None, output_device_index: int | None,
                        seconds: float = 5.0) -> None:
    """
    Records `seconds` from input device, then plays it back through output device.
    Use to confirm Bluetooth call audio routes through PyAudio bidirectionally.
    """
    pya = pyaudio.PyAudio()
    try:
        in_idx  = input_device_index  if input_device_index  is not None else pya.get_default_input_device_info()["index"]
        out_idx = output_device_index if output_device_index is not None else pya.get_default_output_device_info()["index"]

        in_info  = pya.get_device_info_by_index(in_idx)
        out_info = pya.get_device_info_by_index(out_idx)
        print(f"  📥  Input  : [{in_idx}] {in_info['name']}")
        print(f"  📤  Output : [{out_idx}] {out_info['name']}")
        print(f"  🎙️   Recording {seconds:.0f}s — speak now...")

        in_stream = pya.open(
            format=FORMAT, channels=CHANNELS, rate=SEND_SAMPLE_RATE,
            input=True, input_device_index=in_idx, frames_per_buffer=CHUNK_SIZE,
        )
        frames = []
        chunks = int(SEND_SAMPLE_RATE / CHUNK_SIZE * seconds)
        for _ in range(chunks):
            frames.append(in_stream.read(CHUNK_SIZE, exception_on_overflow=False))
        in_stream.close()

        print("  🔊  Playing back...")
        out_stream = pya.open(
            format=FORMAT, channels=CHANNELS, rate=SEND_SAMPLE_RATE,
            output=True, output_device_index=out_idx,
        )
        for chunk in frames:
            out_stream.write(chunk)
        out_stream.close()

        print("  ✅  If you heard your voice, routing works.")
    finally:
        pya.terminate()


# ─────────────────────────────────────────────
#  Courier Call Session
# ─────────────────────────────────────────────
class CourierCallSession:
    def __init__(
        self,
        order_record: dict,
        *,
        enable_text_input: bool = False,
        input_device_index: int | None = None,
        output_device_index: int | None = None,
    ):
        self.record             = order_record
        self.response           = None
        self.enable_text_input  = enable_text_input
        self.input_device_index  = input_device_index
        self.output_device_index = output_device_index

    def _build_greeting(self) -> str:
        r = self.record
        return (
            f"Call the customer now. Details:\n"
            f"  Customer Name : {r['customer_name']}\n"
            f"  Phone         : {r['customer_mobile']}\n"
            f"  Item Price    : {r['item_price']} BDT\n"
            f"  Vendor        : {r['vendor_name']}\n"
            f"  Delivery Date : {r['delivery_date']}\n"
            f"  Order ID      : {r['order_id']}\n\n"
            f"Greet the customer warmly and ask if they will receive the parcel."
        )

    async def run(self):
        print(f"\n{'═'*60}")
        print(f"  📞  Calling : {self.record['customer_name']}")
        print(f"  📱  Mobile  : {self.record['customer_mobile']}")
        print(f"  💰  Price   : {self.record['item_price']} BDT")
        print(f"  📅  Date    : {self.record['delivery_date']}")
        print(f"{'═'*60}")

        max_retries = 3
        for attempt in range(1, max_retries + 1):
            self.response = None
            if attempt > 1:
                wait = attempt * 3
                print(f"  🔄  Retry {attempt}/{max_retries} — waiting {wait}s...")
                await asyncio.sleep(wait)
            try:
                await self._run_once()
                break
            except Exception as e:
                err = str(e)
                retryable = (
                    "1011" in err
                    or "internal error" in err.lower()
                    or "1013" in err
                    or "unavailable" in err.lower()
                )
                if retryable and attempt < max_retries:
                    print(f"  ⚠️   Server error (attempt {attempt}): {e}")
                    continue
                print(f"  ❌  Error: {e}")
                traceback.print_exc()
                break

        if self.response is None:
            print("  ⚠️   No response detected — will_receive not updated.")

    async def _run_once(self):
        pya = pyaudio.PyAudio()
        stop = asyncio.Event()

        session = await _session_service.create_session(
            app_name="courier_app",
            user_id=str(self.record["order_id"]),
            state={"order_id": self.record["order_id"]},
        )

        queue = LiveRequestQueue()
        queue.send_content(types.Content(
            role="user",
            parts=[types.Part(text=self._build_greeting())],
        ))

        async def capture_mic():
            device_index = self.input_device_index
            if device_index is None:
                device_index = pya.get_default_input_device_info()["index"]
            stream = await asyncio.to_thread(
                pya.open, format=FORMAT, channels=CHANNELS,
                rate=SEND_SAMPLE_RATE, input=True,
                input_device_index=device_index,
                frames_per_buffer=CHUNK_SIZE,
            )
            try:
                while not stop.is_set():
                    data = await asyncio.to_thread(
                        stream.read, CHUNK_SIZE, exception_on_overflow=False
                    )
                    queue.send_realtime(
                        types.Blob(mime_type="audio/pcm;rate=16000", data=data)
                    )
            finally:
                stream.close()

        async def receive_and_play():
            device_index = self.output_device_index
            if device_index is None:
                device_index = pya.get_default_output_device_info()["index"]
            out_stream = await asyncio.to_thread(
                pya.open, format=FORMAT, channels=CHANNELS,
                rate=RECEIVE_SAMPLE_RATE, output=True,
                output_device_index=device_index,
            )
            try:
                async for event in _runner.run_live(
                    user_id=str(self.record["order_id"]),
                    session_id=session.id,
                    live_request_queue=queue,
                    run_config=_RUN_CONFIG,
                ):
                    if event.content and event.content.parts:
                        for part in event.content.parts:
                            if part.inline_data:
                                await asyncio.to_thread(
                                    out_stream.write, part.inline_data.data
                                )
                            if part.function_response:
                                result = part.function_response.response
                                self.response = result.get("response")
                                print(f"\n🔔  Response recorded: {self.response}")
                                stop.set()
                                queue.close()

                    if event.input_transcription:
                        print(f"  Customer : {event.input_transcription}")
                    if event.output_transcription:
                        print(f"  Agent    : {event.output_transcription}")

                    if event.error_code:
                        print(f"  ⚠️   Error {event.error_code}: {event.error_message}")
                        stop.set()
                        queue.close()
            finally:
                stop.set()
                out_stream.close()

        try:
            await asyncio.gather(capture_mic(), receive_and_play())
        finally:
            pya.terminate()


# ─────────────────────────────────────────────
#  Daily Workflow
# ─────────────────────────────────────────────
async def run_daily_calls(auto: bool = False):
    pending = list_all_deliveries()
    if not pending:
        return

    for i, record in enumerate(pending, 1):
        print(f"\n[{i}/{len(pending)}] Next: {record['customer_name']} — {record['customer_mobile']}")
        if not auto:
            choice = input("  ENTER to call, 's' to skip, 'q' to quit: ").strip().lower()
            if choice == "q":
                break
            if choice == "s":
                print("  Skipped.")
                continue

        session = CourierCallSession(record)
        await session.run()

    print("\n✅  Daily call session complete.")


# ─────────────────────────────────────────────
#  Entry Point
# ─────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Automated Courier Delivery Confirmation")
    parser.add_argument("--auto", action="store_true",
                        help="Run all calls without manual confirmation between each")
    parser.add_argument("--list-only", action="store_true",
                        help="Only list pending deliveries, no calls")
    parser.add_argument("--list-devices", action="store_true",
                        help="List connected ADB devices and exit (for setup/debugging)")
    parser.add_argument("--list-audio-devices", action="store_true",
                        help="List PyAudio input/output devices and exit (find your Bluetooth index)")
    parser.add_argument("--test-audio", action="store_true",
                        help="Record 5s from --input-device-index, play back through --output-device-index, exit")
    parser.add_argument("--gateway", type=str, default="none", choices=["none", "android"],
                        help="Dialer backend for placing real phone calls")
    parser.add_argument("--adb-serial", type=str, default="",
                        help="ADB device serial (optional; useful if you have multiple phones)")
    parser.add_argument("--adb-path", type=str, default="",
                        help="Full path to adb.exe if adb is not on PATH")
    parser.add_argument("--android-dial-action", type=str, default="CALL", choices=["CALL", "DIAL"],
                        help="Android intent action (CALL = auto-dial, DIAL = may require manual tap)")
    parser.add_argument("--connect-timeout", type=float, default=30.0,
                        help="Seconds to wait for the customer to answer before giving up")
    parser.add_argument("--speakerphone", action="store_true",
                        help="Auto-toggle speakerphone after the call connects (best-effort)")
    parser.add_argument("--dial-delay", type=float, default=0.0,
                        help="Extra seconds to wait after the call connects before AI starts speaking")
    parser.add_argument("--input-device-index", type=int, default=None,
                        help="PyAudio input device index (optional)")
    parser.add_argument("--output-device-index", type=int, default=None,
                        help="PyAudio output device index (optional)")
    parser.add_argument("--enable-text-input", action="store_true",
                        help="Allow typing into the AI during the call (debug)")
    args = parser.parse_args()

    if args.list_audio_devices:
        list_audio_devices()
        raise SystemExit(0)

    if args.test_audio:
        test_audio_loopback(args.input_device_index, args.output_device_index)
        raise SystemExit(0)

    if args.list_devices:
        from android_gateway import AndroidAdbGateway
        devices = AndroidAdbGateway.list_devices(adb_path=args.adb_path or None)
        if not devices:
            print("No ADB devices found. Plug in your phone and run `adb devices` to authorize.")
        else:
            print(f"{'Serial':<24}  State")
            print("─" * 40)
            for serial, state in devices:
                print(f"{serial:<24}  {state}")
        raise SystemExit(0)

    if args.list_only:
        list_all_deliveries()
    else:
        gateway = None
        if args.gateway == "android":
            from android_gateway import AndroidAdbGateway
            gateway = AndroidAdbGateway(
                adb_serial=args.adb_serial or None,
                dial_action=args.android_dial_action,
                adb_path=args.adb_path or None,
            )

        async def run_with_gateway():
            pending = list_all_deliveries()
            if not pending:
                return

            for i, record in enumerate(pending, 1):
                print(f"\n[{i}/{len(pending)}] Next: {record['customer_name']} — {record['customer_mobile']}")
                if not args.auto:
                    choice = input("  ENTER to call, 's' to skip, 'q' to quit: ").strip().lower()
                    if choice == "q":
                        break
                    if choice == "s":
                        print("  Skipped.")
                        continue

                try:
                    if gateway is not None:
                        dial_result = await asyncio.to_thread(gateway.dial, record["customer_mobile"])
                        print(f"  📞  Dial sent ({dial_result.reason}). Waiting for answer...")

                        connected = await asyncio.to_thread(
                            gateway.wait_for_connect, args.connect_timeout
                        )
                        if not connected:
                            print(f"  ⚠️   Customer did not answer within {args.connect_timeout:.0f}s. Skipping.")
                            continue

                        print("  ✅  Call connected.")
                        if args.speakerphone:
                            await asyncio.to_thread(gateway.enable_speakerphone)
                            print("  🔊  Speakerphone toggled.")

                        if args.dial_delay > 0:
                            await asyncio.sleep(float(args.dial_delay))

                    session = CourierCallSession(
                        record,
                        enable_text_input=bool(args.enable_text_input),
                        input_device_index=args.input_device_index,
                        output_device_index=args.output_device_index,
                    )
                    await session.run()
                finally:
                    if gateway is not None:
                        await asyncio.to_thread(gateway.hangup)

            print("\n✅  Daily call session complete.")

        asyncio.run(run_with_gateway())
