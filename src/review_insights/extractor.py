"""Turning review text into category mentions, via Claude."""
from __future__ import annotations

import json
import os
import re

from .errors import NO_API_KEY_MESSAGE, ExtractionError, MissingAPIKeyError
from .models import CATEGORIES, Mention

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 2048

_FENCE_RE = re.compile(r"^```[A-Za-z0-9_-]*[ \t]*\n?(.*?)\n?[ \t]*```$", re.DOTALL)


def parse_llm_response(raw: str) -> list[Mention]:
    text = raw.strip() if isinstance(raw, str) else ""
    m = _FENCE_RE.match(text)
    if m:
        text = m.group(1).strip()
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ExtractionError(f"LLM reply is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise ExtractionError("LLM reply is not a JSON array")
    mentions: list[Mention] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        category, kind, quote = (item.get(k) for k in ("category", "kind", "quote"))
        if not all(isinstance(v, str) for v in (category, kind, quote)):
            continue
        if kind not in ("praise", "complaint"):
            continue
        quote = quote.strip()
        if not quote:
            continue
        if category not in CATEGORIES:
            category = "Other"
        mentions.append(Mention(category, kind, quote))
    return mentions


_PROMPT = """You analyze one restaurant review. Find what the customer praises and what they complain about.

Categories (use exactly these names): {categories}

Reply with a JSON array only, no other text. Each element must look like:
{{"category": "<one of the categories>", "kind": "praise" or "complaint", "quote": "<short excerpt copied from the review>"}}

Rules:
- Judge each mention by its own tone, not by the star rating; a happy review can contain a complaint.
- Keep each quote short and copy it from the review text.
- If there is nothing to report, reply with [].

Review:
{review}"""


class ClaudeExtractor:
    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL):
        key = api_key.strip() if isinstance(api_key, str) else ""
        if not key:
            key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            raise MissingAPIKeyError(NO_API_KEY_MESSAGE)
        self._api_key = key
        self._model = model

    def extract(self, text: str) -> list[Mention]:
        try:
            import anthropic  # lazy: keeps import and __init__ free of network/SDK needs

            client = anthropic.Anthropic(api_key=self._api_key)
            message = client.messages.create(
                model=self._model,
                max_tokens=MAX_TOKENS,
                messages=[
                    {
                        "role": "user",
                        "content": _PROMPT.format(categories=", ".join(CATEGORIES), review=text),
                    }
                ],
            )
            stop_reason = getattr(message, "stop_reason", None)
            reply = "".join(
                block.text for block in message.content if getattr(block, "type", None) == "text"
            )
        except Exception as exc:
            raise ExtractionError(f"Claude request failed: {exc}") from exc
        if stop_reason == "max_tokens":
            raise ExtractionError(
                "Claude's reply was cut off before it finished (the review may be too long)"
            )
        return parse_llm_response(reply)
