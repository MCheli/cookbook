"""Who wrote an AI recipe (`Recipe.ai_meta`), set by the server only.

The AI endpoints return a draft for review and the browser saves it later with POST /recipes, so
the model and prompt have to make a round trip through the client. They go out signed (an HMAC
over the model and prompt with a key derived from the server's JWT secret); a save keeps them only
if the signature matches, and stamps its own time. Anything else a client sends as ai_meta is
dropped, so nobody can label a recipe as written by a model that didn't write it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from datetime import UTC, datetime

from app.config import settings

PROMPT_MAX = 1000


def _key() -> bytes:
    return hmac.new(settings.JWT_SECRET.encode(), b"cookbook ai_meta v1", hashlib.sha256).digest()


def _sig(model: str, prompt: str) -> str:
    msg = json.dumps([model, prompt], ensure_ascii=False).encode()
    return hmac.new(_key(), msg, hashlib.sha256).hexdigest()


def issue(model: str, prompt: str) -> dict:
    """ai_meta for an AI endpoint's response; the client sends it back unchanged when saving."""
    prompt = (prompt or "")[:PROMPT_MAX]
    return {"model": model, "prompt": prompt, "sig": _sig(model, prompt)}


def from_client(meta: object) -> dict | None:
    """The ai_meta to store for a client's save: only one this server issued, re-stamped."""
    if not isinstance(meta, dict):
        return None
    model, prompt, sig = meta.get("model"), meta.get("prompt"), meta.get("sig")
    if not (isinstance(model, str) and isinstance(prompt, str) and isinstance(sig, str)):
        return None
    if not hmac.compare_digest(sig, _sig(model, prompt)):
        return None
    return {"model": model, "prompt": prompt, "created_at": datetime.now(UTC).isoformat()}
