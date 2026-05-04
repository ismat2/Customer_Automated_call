# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Automated courier delivery confirmation system. It calls customers via the Gemini Live API (real-time voice AI in Bangla/English), asks if they'll receive their parcel, and writes their YES/NO answer back to PostgreSQL.

## Commands

This project uses `uv` for dependency management (Python 3.14).

```bash
# Install dependencies (includes google-adk)
uv sync

# Run interactive daily calls (prompts before each call)
uv run python courier_service.py

# Run all pending calls without manual confirmation
uv run python courier_service.py --auto

# List pending deliveries without calling
uv run python courier_service.py --list-only

# List connected ADB devices (setup check)
uv run python courier_service.py --list-devices

# Use Android phone (ADB) to place real outbound calls + auto-speakerphone
uv run python courier_service.py --gateway android --speakerphone --connect-timeout 30

# Smoke-test Gemini Live API connectivity
uv run python test_live.py

# Verify PostgreSQL connectivity and inspect table schema/rows
uv run python db_check.py

# List available Gemini Live model names from the API
uv run python list_models.py
```

## Architecture

### Core files

- **`courier_service.py`** — the main application. Contains `CourierCallSession`, DB helpers, ADK agent/runner setup, and the CLI entry point. This is what you actually run.
- **`android_gateway.py`** — `AndroidAdbGateway`: places outbound calls using `adb shell am start` with a `tel:` URI, then sends KEYCODE_ENDCALL to hang up.
- **`gsm_gateway.py`** — `GsmModemGateway`: places calls via AT commands (`ATD...;`) over a serial port. Normalises Bangladeshi numbers to `008801…` format. (Not wired into CLI yet.)
- **`main.py`** — stub (not the entry point).

### ADK integration (`google-adk`)

`courier_service.py` uses Google ADK (`google-adk`) rather than the raw `google-genai` Live WebSocket API. Key module-level singletons:

| Object | Type | Role |
|---|---|---|
| `_agent` | `Agent` | Gemini Live agent with `record_customer_response` tool |
| `_session_service` | `InMemorySessionService` | Stores session state and history |
| `_runner` | `Runner` | Wires agent + session service together |
| `_RUN_CONFIG` | `RunConfig` | BIDI audio streaming + transcriptions |

### Call session lifecycle (`CourierCallSession._run_once`)

Each call creates an ADK session with `order_id` in state, then runs two concurrent coroutines:

| Coroutine | Role |
|---|---|
| `capture_mic` | Captures mic via PyAudio → `queue.send_realtime()` |
| `receive_and_play` | Consumes `runner.run_live()` events → plays audio, watches for tool response |

ADK handles tool execution automatically. When the model calls `record_customer_response`, ADK executes it (which writes to PostgreSQL) and the `function_response` event signals the call is done.

### Response detection

Instead of regex scanning text output, the model calls the `record_customer_response(response)` tool with `"YES"` or `"NO"`. The tool reads `order_id` from session state and calls `update_will_receive()` directly. This works reliably with `response_modalities=["AUDIO"]` where text output is not available.

### Android calling flow (`--gateway android`)

When `--gateway android` is used, each call goes:

1. `AndroidAdbGateway.dial()` sends `am start -a android.intent.action.CALL -d tel:<num>` via ADB
2. `wait_for_connect()` polls `dumpsys telephony.registry` for `mCallState=2` (OFFHOOK) until the customer answers or `--connect-timeout` elapses
3. If `--speakerphone` is set, `enable_speakerphone()` sends `KEYCODE_SPEAKERPHONE` (best-effort)
4. `CourierCallSession.run()` starts the ADK voice session — PC mic captures customer audio, PC speaker plays AI response
5. On exit, `hangup()` sends `KEYCODE_ENDCALL`

**Audio routing** is the user's responsibility — ADB can place the call but cannot route the call audio between phone and PC. Two practical options:

- **Bluetooth pairing** (recommended): Pair the phone with the PC. After answering the call on the phone, set the call audio output to the paired PC. The PC's mic and speaker then become the call's mic and speaker.
- **Speakerphone + physical proximity**: Use `--speakerphone`, place the phone close to the PC mic. Lower fidelity, no setup, but background noise becomes a problem.

#### First-time Bluetooth audio setup (macOS)

1. **Pair the phone with the Mac**: System Settings → Bluetooth → enable Bluetooth on both, pair from either side.
2. **Find the Bluetooth audio device index in PyAudio**:
   ```bash
   uv run python courier_service.py --list-audio-devices
   ```
   Look for a row containing your phone's name (e.g. "Pixel-8" or similar). Note its index for both input (`in` column ≥ 1) and output (`out` column ≥ 1) — usually the same index has both.
3. **Verify bidirectional routing without involving the AI**:
   ```bash
   uv run python courier_service.py --test-audio --input-device-index N --output-device-index M
   ```
   Speak into the phone for 5 seconds. You should hear yourself played back through the same Bluetooth path. If you do, routing works.
4. **Place a real call**:
   ```bash
   uv run python courier_service.py --gateway android --speakerphone \
     --input-device-index N --output-device-index M
   ```
   After the customer answers, on the phone tap the audio output icon and select the Mac's Bluetooth as the call audio output. The AI will then hear and be heard through the cellular call.

### Database

PostgreSQL at `DB_CONFIG` (hardcoded host `202.4.127.188`, db `superset_analysis`). Table: `courier_delivery_list`. Pending deliveries are those where `delivery_date` is today or yesterday and `will_receive` is NULL or empty.

### Environment

`GOOGLE_API_KEY` (or `GEMINI_API_KEY`) must be set — either via `.env` file or shell environment. ADK reads `GOOGLE_GENAI_USE_VERTEXAI=FALSE` and `GOOGLE_API_KEY` by default. Set `GOOGLE_GENAI_USE_VERTEXAI=FALSE` to use Google AI Studio (non-GCP).
