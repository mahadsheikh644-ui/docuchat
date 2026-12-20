"""Create .env from .env.example with a random admin key. Never overwrites an existing .env."""

import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
env = root / ".env"
if env.exists():
    sys.exit(".env already exists; edit it instead.")
text = (root / ".env.example").read_text(encoding="utf-8")
key = secrets.token_urlsafe(24)
env.write_text(text.replace("ADMIN_API_KEY=change-me", f"ADMIN_API_KEY={key}"), encoding="utf-8")
print(f"Created .env. Your admin key: {key}")
print("Add your Claude API key to ANTHROPIC_API_KEY in .env, or set LLM_PROVIDER=offline.")
