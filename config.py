import os
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN = os.getenv("DISCORD_TOKEN")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///sentinel.db")

# Sentinel Identity
NAME = "Sentinel"
TAGLINE = "The AI brain that understands your Discord server."

# TOS & Privacy Summaries as per requirements
TOS_SUMMARY = """
**Sentinel Terms of Service (Summary)**
- Sentinel provides automated moderation assistance only.
- Server owners are fully responsible for moderation decisions.
- Sentinel actions are advisory unless explicitly enabled.
- Sentinel may not be used for illegal, abusive, or malicious purposes.
- Abuse of the bot may result in service restriction.
- Service is provided “as-is” without guarantees.
"""

PRIVACY_POLICY_SUMMARY = """
**Sentinel Privacy Policy (Summary)**
- Sentinel does not read or store private messages (DMs).
- Message processing is limited to servers where installed.
- Server data is isolated and never shared.
- Memory features are opt-in only.
- No selling or sharing of data.
- Server owners may request data deletion at any time.
"""
