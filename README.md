# Customer Automated Call

> Real-time AI-driven courier delivery confirmation calls in Bangla & English.

The system pulls pending deliveries from PostgreSQL, places an outbound call (via a connected Android phone over ADB or — planned — Twilio), and runs a real-time voice conversation using Google's Gemini Live API through the Agent Development Kit (ADK). The customer's YES/NO answer is captured via an ADK tool call and written back to the database.

---

## Architecture at a glance

```
┌──────────────────┐    SQL     ┌──────────────────────┐
│  PostgreSQL DB   │◄──────────►│   courier_service.py │
│ courier_delivery │            │  (CLI + orchestrator)│
└──────────────────┘            └──────────┬───────────┘
                                           │
                       ┌───────────────────┼───────────────────┐
                       ▼                   ▼                   ▼
              ┌────────────────┐  ┌────────────────┐  ┌────────────────┐
              │ AndroidAdbGw   │  │  ADK Agent     │  │   PyAudio I/O  │
              │ (places call)  │  │ Runner + Tool  │  │  mic + speaker │
              └───────┬────────┘  └────────┬───────┘  └────────┬───────┘
                      │                    │                    │
                      ▼                    ▼                    ▼
                Android phone     Gemini Live API         Audio devices
                 (cellular)      (gemini-3.1-flash-       (headset / BT /
                                  live-preview)           hardware loop)
```

---

## Prerequisites

- **Python 3.14** (see `.python-version`)
- **uv** for dependency management (`brew install uv` or [astral.sh/uv](https://docs.astral.sh/uv/))
- **PostgreSQL** access — the project currently points to a hosted DB (see [Configuration](#configuration))
- **Google AI Studio API key** — get one at [aistudio.google.com](https://aistudio.google.com/apikey)
- **Optional:** Android phone + USB cable + ADB installed (for cellular outbound calls)
- **Optional:** PortAudio (PyAudio's backend) — `brew install portaudio` if `pip install pyaudio` fails

---

## Installation

```bash
git clone <this-repo>
cd Customer_Automated_call
uv sync
```

`uv sync` reads [pyproject.toml](pyproject.toml) and creates a `.venv/` with `google-adk`, `google-genai`, `psycopg2-binary`, `pyaudio`, etc.

---

## Configuration

Create a `.env` in the project root:

```bash
GOOGLE_GENAI_USE_VERTEXAI=FALSE
GOOGLE_API_KEY=your_google_ai_studio_key
```

The DB credentials are currently hard-coded in [courier_service.py](courier_service.py) under `DB_CONFIG` (host `202.4.127.188`, db `superset_analysis`, table `courier_delivery_list`). Move them to `.env` before deploying.

The expected table schema:
```sql
order_id, customer_name, vendor_name, customer_mobile,
item_price, delivery_date, will_receive
```
"Pending" deliveries = `delivery_date IN (today, yesterday) AND (will_receive IS NULL OR will_receive = '')`.

---

## Quick start — local without a phone

The fastest way to interact with the agent — no DB rows needed, no phone needed:

```bash
uv run adk web
```

Open [http://localhost:8000](http://localhost:8000), pick **courier_agent** from the dropdown, click the **phone icon** at the bottom right to switch to voice mode, and talk to the agent. A sample order is baked into [courier_agent/agent.py](courier_agent/agent.py) so the conversation has context.

---

## CLI reference

All commands run through `uv run python courier_service.py`:

| Command | Purpose |
|---|---|
| `--list-only` | Just print pending deliveries, no calls |
| *(no flags)* | Interactive: prompts before each call |
| `--auto` | Run all pending calls back-to-back, no prompts |
| `--list-devices` | Show connected ADB phones |
| `--list-audio-devices` | Show all PyAudio I/O devices (find your BT/headset index) |
| `--test-audio --input-device-index N --output-device-index M` | 5-second loopback test — record from N, play to M |
| `--gateway android` | Use a USB-connected Android phone to dial |
| `--speakerphone` | Auto-enable speakerphone after the call connects |
| `--connect-timeout 30` | Seconds to wait for customer to answer (then skip) |
| `--input-device-index N` `--output-device-index M` | Pin the agent's mic/speaker to specific PyAudio devices |

Other utility scripts:

```bash
uv run python db_check.py        # PostgreSQL connectivity + schema dump
uv run python test_live.py       # Gemini Live API smoke test
uv run python list_models.py     # List available Live API model names
```

---

## Running a real call

The interactive flow:

```bash
uv run python courier_service.py --gateway android --speakerphone \
  --input-device-index N --output-device-index M
```

What happens for each pending delivery:
1. CLI prints the next customer and waits for ENTER / `s` (skip) / `q` (quit)
2. `AndroidAdbGateway.dial()` sends `am start -a android.intent.action.CALL -d tel:<num>` to the phone via ADB
3. `wait_for_connect()` polls `dumpsys telephony.registry` for `mCallState=2` (OFFHOOK) — i.e. customer answered
4. If `--speakerphone`, `enable_speakerphone()` taps `KEYCODE_SPEAKERPHONE`
5. `CourierCallSession.run()` connects to Gemini via ADK's `runner.run_live()`
6. Mic capture (PyAudio) → ADK → Gemini → AI voice → PyAudio playback
7. When the AI determines YES/NO, it calls `record_customer_response(response)` — the tool writes to PostgreSQL via `update_will_receive()`
8. Tool's `function_response` event signals the call is done; ADB sends `KEYCODE_ENDCALL`

---

## ⚠️ Audio routing reality check (macOS)

Placing the call from the phone is the easy part. **Routing the call's audio to the Mac's mic/speaker is the hard part.** ADB cannot do this — only Bluetooth, hardware, or telephony APIs can.

What we discovered while testing:
- **Bluetooth pairing alone does NOT work.** macOS only acts as a Bluetooth handsfree device for **iPhones** (via Continuity). Android phones paired with a Mac stay at the BLE GATT layer; no HFP/A2DP audio profile activates. You can confirm this with `system_profiler SPBluetoothDataType` — look for `Services: 0x900000 < GATT ACL >` only — no audio services.
- **scrcpy v2.x audio forwarding** is one-way only (phone → PC). Customer can't hear the AI.
- **What does work:** see the next section.

### Working options

| Option | Mechanism | Cost |
|---|---|---|
| Hardware loopback | TRRS cable from phone's 3.5mm jack to Mac mini's audio in/out + a small USB audio interface for bidirectional routing | $20-40 hardware, then free |
| Linux dev machine | PulseAudio + bluez-alsa supports HFP-HF role for Android phones | Free, requires Linux |
| Twilio Programmable Voice | Skip the physical phone entirely; AI connects to Twilio call via WebSocket | ~$0.01-0.03/min |

---

## Project structure

```
.
├── courier_service.py        Main orchestrator: CLI, DB helpers, ADK setup, call session
├── courier_agent/
│   ├── __init__.py           Package marker for `adk web` discovery
│   └── agent.py              Sample-order ADK agent for adk web testing
├── android_gateway.py        AndroidAdbGateway: dial / wait_for_connect / speakerphone / hangup
├── gsm_gateway.py            GsmModemGateway via AT commands (not wired into CLI yet)
├── db_check.py               PostgreSQL connectivity + schema diagnostic
├── test_live.py              Gemini Live API smoke test (no DB, no PyAudio)
├── list_models.py            List available Live API model names
├── pyproject.toml            uv project file
├── requirements.txt          Mirror for non-uv users
├── .python-version           3.14
├── CLAUDE.md                 Detailed guide for AI coding assistants
└── .claude/skills/google-adk.md   Reference doc for ADK v1.32.0
```

---

## How the ADK pieces fit together

[courier_service.py](courier_service.py) sets up four module-level singletons:

```python
_agent           = Agent(name=..., model=..., tools=[record_customer_response], instruction=SYSTEM_PROMPT)
_session_service = InMemorySessionService()
_runner          = Runner(app_name="courier_app", agent=_agent, session_service=_session_service)
_RUN_CONFIG      = RunConfig(streaming_mode=BIDI, response_modalities=["AUDIO"], ...)
```

For each call, `CourierCallSession._run_once()`:
1. Creates an ADK session pre-populated with `state={"order_id": ...}`
2. Wraps a `LiveRequestQueue`, sends the order context as the opening user turn
3. Spawns two coroutines via `asyncio.gather`:
   - `capture_mic` — reads PyAudio frames and pushes them via `queue.send_realtime()`
   - `receive_and_play` — consumes `runner.run_live(...)` events; on `part.function_response`, the call is complete

The `record_customer_response` tool reads `order_id` from `tool_context.state` and writes to PostgreSQL — **this is the YES/NO bridge**. The previous regex-on-text approach didn't work with `response_modalities=["AUDIO"]` because the model never emits text in audio-only mode.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `1008 None. Operation is not implemented...` from Live API | Wrong model name | Run `list_models.py` and update `MODEL` |
| `adk web` shows "No agents found" | Run from project root, not from inside `courier_agent/` | `cd` to project root and re-run |
| AI plays audio on Mac but customer hears nothing | Audio routing problem (see above) | Use hardware loopback or Twilio |
| `pyaudio` install fails on macOS | PortAudio missing | `brew install portaudio` then re-run `uv sync` |
| `record_customer_response` runs but DB isn't updated | `order_id` is None in session state | Check `_run_once` passes `state={"order_id": ...}` to `create_session` |
| Customer answered but AI keeps waiting | `wait_for_connect()` timed out before OFFHOOK | Increase `--connect-timeout`, or check that ADB sees the right call state |

---

## Roadmap

<!-- TODO: User to fill in 5-10 lines.

This is the one section that genuinely needs your input — not a guess from the code.
What are the next ~3-5 things you actually plan to ship? Examples of the kinds of items
that belong here:

- "Move DB credentials out of source code into .env"  (tactical)
- "Migrate from ADB-via-USB to Twilio Programmable Voice for production reliability"  (strategic)
- "Add multi-language detection so the agent picks Bangla/English/Hindi based on first reply"  (feature)
- "Schedule daily 09:00 cron run via system launcher"  (ops)
- "Capture call recordings to CALL_RECORDINGS/ for QA"  (already in .gitignore, hint that you're planning this)

Write them in priority order. Each item: one line, verb-first.
Replace this comment block with the actual list.
-->

---

## License

TBD
