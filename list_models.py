"""Run this to find the correct Live API model name for your SDK version."""
import os
from google import genai

client = genai.Client(
    http_options={"api_version": "v1alpha"},
    api_key=os.environ.get("GEMINI_API_KEY"),
)

print("Available models that support Live API:\n")
for model in client.models.list():
    name = model.name
    if "live" in name.lower() or "flash" in name.lower():
        print(f"  {name}")
