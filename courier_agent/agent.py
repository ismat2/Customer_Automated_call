"""
ADK web entry point — exposes root_agent for `adk web` and `adk run`.

Usage:
    adk web          # browser UI with mic support at http://localhost:8000
    adk run agent    # CLI text-based interaction

A sample order is embedded in the instruction so the agent can start the
conversation immediately without needing a live DB connection.
"""

from google.adk.agents import Agent
from courier_service import record_customer_response

SAMPLE_ORDER = """
  Customer Name : Rahim Uddin
  Phone         : 01712345678
  Item Price    : 850 BDT
  Vendor        : Daraz
  Delivery Date : Today
  Order ID      : 9001
"""

root_agent = Agent(
    name="courier_voice_agent_test",
    model="gemini-3.1-flash-live-preview",
    instruction=f"""You are an automated courier delivery confirmation agent.

You have a delivery to confirm for this order:
{SAMPLE_ORDER}

Your job:
1. Greet the customer warmly.
2. Inform them about their pending parcel.
3. Ask whether they will be available to receive it.
4. When you clearly determine YES or NO, call record_customer_response.

Rules:
- Start in Bangla. Switch to English if the customer replies in English.
- Be concise — this is a voice call.
- yes / haan / ji / okay / sure → record_customer_response("YES")
- no / nah / not available / later → record_customer_response("NO")
""",
    tools=[record_customer_response],
)
