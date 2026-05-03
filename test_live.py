import os
import asyncio
from google import genai
from google.genai import types

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

MODEL = "gemini-3.1-flash-live-preview"

CONFIG = types.LiveConnectConfig(
    response_modalities=["AUDIO"],
    speech_config=types.SpeechConfig(
        voice_config=types.VoiceConfig(
            prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name="Zephyr")
        )
    ),
)

async def main():
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        print("ERROR: GEMINI_API_KEY is not set in this terminal.")
        print("PowerShell example:")
        print('  $env:GEMINI_API_KEY="YOUR_KEY_HERE"')
        print("Or add GEMINI_API_KEY=... to a .env file in this folder.")
        return

    print(f"Connecting to Live model: {MODEL}")
    client = genai.Client(
        api_key=api_key,
        http_options={"api_version": "v1alpha"},
    )

    try:
        async with client.aio.live.connect(model=MODEL, config=CONFIG) as session:
            print("Connected. Sending prompt...")
            prompt = "বাংলায় বলুন: হ্যালো, আপনি কেমন আছেন?"

            # Primary way: client content with explicit turn control
            await session.send_client_content(
                turns={"role": "user", "parts": [{"text": prompt}]},
                turn_complete=True,
            )

            # Fallback: some Live backends only react to realtime text input
            try:
                await session.send_realtime_input(text=prompt)
            except Exception as e:
                print("Note: send_realtime_input(text=...) not accepted:", e)

            async def wait_for_audio():
                turn = session.receive()
                async for r in turn:
                    if r.text:
                        # Some configs/models may emit text events; useful for debugging.
                        print("TEXT:", r.text.strip())
                    if r.data:
                        print("OK: got audio bytes", len(r.data))
                        return True
                return False

            ok = await asyncio.wait_for(wait_for_audio(), timeout=60)
            if not ok:
                print("FAILED: Live session ended without audio.")
    except asyncio.TimeoutError:
        print("FAILED: Timed out waiting for audio (60s).")
    except Exception as e:
        print(f"FAILED: {type(e).__name__}: {e}")

asyncio.run(main())