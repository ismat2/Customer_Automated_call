"""
Automated Courier Service - Gemini Live API + PostgreSQL Integration

Requirements:
    pip install google-genai opencv-python pyaudio pillow mss psycopg2-binary

Actual table columns (from DB):
    order_id, customer_name, vendor_name, customer_mobile,
    item_price, delivery_date, will_receive
"""

import os
import asyncio
import base64
import io
import traceback
import re
from functools import cache
from datetime import date, timedelta
from contextlib import contextmanager

import cv2
import pyaudio
import PIL.Image
import argparse
import psycopg2
import psycopg2.extras

from google import genai
from google.genai import types

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


def require_gemini_api_key() -> str:
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not key:
        raise SystemExit(
            "GEMINI_API_KEY is not set.\n"
            "PowerShell (this session only):\n"
            '  $env:GEMINI_API_KEY="YOUR_KEY"\n'
            "Or create a file named .env in this folder with:\n"
            "  GEMINI_API_KEY=YOUR_KEY\n"
            "See: https://ai.google.dev/gemini-api/docs/api-key"
        )
    return key


@cache
def gemini_client() -> genai.Client:
    return genai.Client(
        api_key=require_gemini_api_key(),
        http_options={"api_version": "v1alpha"},
    )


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
#  Audio / Gemini Configuration
# ─────────────────────────────────────────────
FORMAT              = pyaudio.paInt16
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024

MODEL        = "gemini-3.1-flash-live-preview"
DEFAULT_MODE = "none"

SYSTEM_PROMPT = """You are an automated courier delivery confirmation agent.

Your job:
1. Inform the customer about their pending parcel delivery.
2. Ask whether they will be available to receive the parcel.
3. Based on their answer, classify the response as YES or NO.

Rules:
- Be polite, professional and concise.
- Start the call in Bangla (Bangladesh Bengali). If the customer replies in English, you may continue in English.
- If customer says yes / haan / ji / okay / sure / ready → classify as YES.
- If customer says no / nah / not available / later / cancel → classify as NO.
- Always end the call politely.

When you have determined the customer's intent, output EXACTLY one of these lines:
  CUSTOMER_RESPONSE: YES
  CUSTOMER_RESPONSE: NO
"""

CONFIG = types.LiveConnectConfig(
    # Native-audio Live models do not support TEXT response modality.
    # Keep AUDIO-only for widest compatibility.
    response_modalities=["AUDIO"],
    media_resolution="MEDIA_RESOLUTION_MEDIUM",
    speech_config=types.SpeechConfig(
        voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")
        )
    ),
    context_window_compression=types.ContextWindowCompressionConfig(
        trigger_tokens=104857,
        sliding_window=types.SlidingWindow(target_tokens=52428),
    ),
    system_instruction=types.Content(
        parts=[types.Part.from_text(text=SYSTEM_PROMPT)],
        role="user",
    ),
)

pya = pyaudio.PyAudio()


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
#  Gemini Live Call Session
# ─────────────────────────────────────────────
class CourierCallSession:
    def __init__(
        self,
        order_record: dict,
        video_mode: str = DEFAULT_MODE,
        *,
        enable_text_input: bool = False,
        input_device_index: int | None = None,
        output_device_index: int | None = None,
    ):
        self.record      = order_record
        self.video_mode  = video_mode
        self.response    = None
        self.enable_text_input = enable_text_input
        self.input_device_index = input_device_index
        self.output_device_index = output_device_index

        self.audio_in_queue = None
        self.out_queue      = None
        self.session        = None
        self.audio_stream   = None
        self._stop_event    = asyncio.Event()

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

    async def send_text(self):
        print("  [Type a message or 'q' to end this call]")
        while not self._stop_event.is_set():
            text = await asyncio.to_thread(input, "  msg> ")
            if text.lower() == "q":
                self._stop_event.set()
                break
            if self.session:
                await self.session.send_client_content(turns={"role": "user", "parts": [{"text": text or "."}]}, turn_complete=True)

    async def listen_audio(self):
        if self.input_device_index is None:
            mic_info = pya.get_default_input_device_info()
            device_index = mic_info["index"]
        else:
            device_index = self.input_device_index
        self.audio_stream = await asyncio.to_thread(
            pya.open,
            format=FORMAT, channels=CHANNELS, rate=SEND_SAMPLE_RATE,
            input=True, input_device_index=device_index,
            frames_per_buffer=CHUNK_SIZE,
        )
        while not self._stop_event.is_set():
            data = await asyncio.to_thread(
                self.audio_stream.read, CHUNK_SIZE, exception_on_overflow=False
            )
            if self.out_queue:
                await self.out_queue.put({"data": data, "mime_type": "audio/pcm"})

    def _get_frame(self, cap):
        ret, frame = cap.read()
        if not ret:
            return None
        frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        img = PIL.Image.fromarray(frame_rgb)
        img.thumbnail([1024, 1024])
        buf = io.BytesIO()
        img.save(buf, format="jpeg")
        buf.seek(0)
        return {"mime_type": "image/jpeg", "data": base64.b64encode(buf.read()).decode()}

    async def get_frames(self):
        cap = await asyncio.to_thread(cv2.VideoCapture, 0)
        while not self._stop_event.is_set():
            frame = await asyncio.to_thread(self._get_frame, cap)
            if frame and self.out_queue:
                await self.out_queue.put(frame)
            await asyncio.sleep(1.0)
        cap.release()

    async def send_realtime(self):
        while not self._stop_event.is_set():
            if self.out_queue:
                msg = await self.out_queue.get()
                if self.session:
                    if msg.get("mime_type", "").startswith("audio"):
                        await self.session.send_realtime_input(
                            audio=types.Blob(data=msg["data"], mime_type="audio/pcm")
                        )
                    else:
                        await self.session.send_realtime_input(
                            video=types.Blob(data=msg["data"], mime_type=msg["mime_type"])
                        )

    async def receive_audio(self):
        pattern = re.compile(r"CUSTOMER_RESPONSE:\s*(YES|NO)", re.IGNORECASE)
        accumulated_text = ""
        while not self._stop_event.is_set():
            if self.session:
                try:
                    turn = self.session.receive()
                    async for response in turn:
                        if data := response.data:
                            self.audio_in_queue.put_nowait(data)
                        if text := response.text:
                            print(text, end="", flush=True)
                            accumulated_text += text
                            m = pattern.search(accumulated_text)
                            if m:
                                self.response = m.group(1).upper()
                                print(f"\n\n🔔  Customer response detected: {self.response}")
                                update_will_receive(self.record["order_id"], self.response)
                                self._stop_event.set()
                                return
                    while not self.audio_in_queue.empty():
                        self.audio_in_queue.get_nowait()
                except Exception as e:
                    # Live sessions can close with API policy/internal errors; end gracefully.
                    print(f"\n  ⚠️   Live session ended: {e}")
                    self._stop_event.set()
                    return

    async def play_audio(self):
        if self.output_device_index is None:
            output_device_index = pya.get_default_output_device_info()["index"]
        else:
            output_device_index = self.output_device_index
        stream = await asyncio.to_thread(
            pya.open, format=FORMAT, channels=CHANNELS,
            rate=RECEIVE_SAMPLE_RATE, output=True,
            output_device_index=output_device_index,
        )
        while not self._stop_event.is_set():
            if self.audio_in_queue:
                bytestream = await self.audio_in_queue.get()
                await asyncio.to_thread(stream.write, bytestream)

    async def run(self):
        print(f"\n{'═'*60}")
        print(f"  📞  Calling : {self.record['customer_name']}")
        print(f"  📱  Mobile  : {self.record['customer_mobile']}")
        print(f"  💰  Price   : {self.record['item_price']} BDT")
        print(f"  📅  Date    : {self.record['delivery_date']}")
        print(f"{'═'*60}")

        max_retries = 3
        for attempt in range(1, max_retries + 1):
            self._stop_event.clear()
            self.response = None
            try:
                if attempt > 1:
                    wait = attempt * 3
                    print(f"  🔄  Retry {attempt}/{max_retries} — waiting {wait}s before reconnecting...")
                    await asyncio.sleep(wait)

                async with (
                    gemini_client().aio.live.connect(model=MODEL, config=CONFIG) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session        = session
                    self.audio_in_queue = asyncio.Queue()
                    self.out_queue      = asyncio.Queue(maxsize=5)

                    await session.send_client_content(
                        turns={"role": "user", "parts": [{"text": self._build_greeting()}]},
                        turn_complete=True,
                    )

                    if self.enable_text_input:
                        tg.create_task(self.send_text())
                    tg.create_task(self.send_realtime())
                    tg.create_task(self.listen_audio())
                    tg.create_task(self.receive_audio())
                    tg.create_task(self.play_audio())
                    if self.video_mode == "camera":
                        tg.create_task(self.get_frames())

                    await self._stop_event.wait()

                break

            except asyncio.CancelledError:
                break
            except ExceptionGroup as eg:
                if self.audio_stream:
                    self.audio_stream.close()
                retryable = any(
                    "1011" in str(e)
                    or "internal error" in str(e).lower()
                    or "1013" in str(e)
                    or "unavailable" in str(e).lower()
                    or "1008" in str(e)
                    for e in eg.exceptions
                )
                if retryable and attempt < max_retries:
                    print(f"  ⚠️   Gemini server error (attempt {attempt}): {eg.exceptions[0]}")
                    continue
                traceback.print_exception(eg)
                break
            except Exception as e:
                err = str(e)
                retryable = (
                    "1011" in err
                    or "internal error" in err.lower()
                    or "1013" in err
                    or "1008" in err
                )
                if retryable and attempt < max_retries:
                    print(f"  ⚠️   Gemini server error (attempt {attempt}): {e}")
                    continue
                print(f"  ❌  Unexpected error: {e}")
                break

        if self.response is None:
            print("  ⚠️   No response detected — will_receive not updated.")


# ─────────────────────────────────────────────
#  Daily Workflow
# ─────────────────────────────────────────────
async def run_daily_calls(video_mode: str = DEFAULT_MODE, auto: bool = False):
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

        session = CourierCallSession(record, video_mode=video_mode)
        await session.run()

    print("\n✅  Daily call session complete.")


# ─────────────────────────────────────────────
#  Entry Point
# ─────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Automated Courier Delivery Confirmation")
    parser.add_argument("--mode", type=str, default=DEFAULT_MODE,
                        choices=["camera", "screen", "none"])
    parser.add_argument("--auto", action="store_true",
                        help="Run all calls without manual confirmation between each")
    parser.add_argument("--list-only", action="store_true",
                        help="Only list pending deliveries, no calls")
    parser.add_argument("--gateway", type=str, default="none", choices=["none", "android"],
                        help="Dialer backend for placing real phone calls")
    parser.add_argument("--adb-serial", type=str, default="",
                        help="ADB device serial (optional; useful if you have multiple phones)")
    parser.add_argument("--adb-path", type=str, default="",
                        help="Full path to adb.exe if adb is not on PATH")
    parser.add_argument("--android-dial-action", type=str, default="CALL", choices=["CALL", "DIAL"],
                        help="Android intent action to start a call (CALL = auto, DIAL = may require manual tap)")
    parser.add_argument("--dial-delay", type=float, default=12.0,
                        help="Seconds to wait after dialing before starting AI audio")
    parser.add_argument("--input-device-index", type=int, default=None,
                        help="PyAudio input device index (optional)")
    parser.add_argument("--output-device-index", type=int, default=None,
                        help="PyAudio output device index (optional)")
    parser.add_argument("--enable-text-input", action="store_true",
                        help="Allow typing into the AI during the call (optional)")
    args = parser.parse_args()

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
                        print(f"  Dial status: connected={dial_result.connected} reason={dial_result.reason}")
                        await asyncio.sleep(float(args.dial_delay))

                    session = CourierCallSession(
                        record,
                        video_mode=args.mode,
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
