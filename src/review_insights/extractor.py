"""Turning review text into category mentions, via Claude."""
from __future__ import annotations

import json
import os
import re

from .errors import NO_API_KEY_MESSAGE, ExtractionError, InputError, MissingAPIKeyError
from .models import CATEGORIES, Mention

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 2048
MAX_TOKENS_BATCH = 16000
_MAX_BATCH_TEXTS = 100

_FENCE_RE = re.compile(r"^```[A-Za-z0-9_-]*[ \t]*\n?(.*?)\n?[ \t]*```$", re.DOTALL)


def _load_array(raw: str) -> list:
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
    return data


def _mention_of(item) -> Mention | None:
    """Shared per-element rules; None means the element is dropped."""
    if not isinstance(item, dict):
        return None
    category, kind, quote = (item.get(k) for k in ("category", "kind", "quote"))
    if not all(isinstance(v, str) for v in (category, kind, quote)):
        return None
    if kind not in ("praise", "complaint"):
        return None
    quote = quote.strip()
    if not quote:
        return None
    if category not in CATEGORIES:
        category = "Other"
    return Mention(category, kind, quote)


def parse_llm_response(raw: str) -> list[Mention]:
    mentions = (_mention_of(item) for item in _load_array(raw))
    return [m for m in mentions if m is not None]


def parse_batch_response(raw: str, n: int) -> list[list[Mention]]:
    result: list[list[Mention]] = [[] for _ in range(n)]
    for item in _load_array(raw):
        mention = _mention_of(item)
        if mention is None:
            continue
        rid = item.get("id")
        if isinstance(rid, bool) or not isinstance(rid, int) or not 1 <= rid <= n:
            continue
        result[rid - 1].append(mention)
    return result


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

_BATCH_PROMPT = """You analyze several restaurant reviews. For each review, find what the customer praises and what they complain about.

Categories (use exactly these names): {categories}

Reply with a JSON array only, no other text. Each element must look like:
{{"id": <review number>, "category": "<one of the categories>", "kind": "praise" or "complaint", "quote": "<short excerpt copied from that review>"}}

Rules:
- "id" is the number of the review the mention comes from; one review may have several elements.
- Judge each mention by its own tone, not by the star rating; a happy review can contain a complaint.
- Keep each quote short and copy it from that review's text.
- Reviews with nothing to report get no elements. If there is nothing at all, reply with [].

Reviews:
{reviews}"""


class ClaudeExtractor:
    def __init__(self, api_key: str | None = None, model: str = DEFAULT_MODEL):
        key = api_key.strip() if isinstance(api_key, str) else ""
        if not key:
            key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if not key:
            raise MissingAPIKeyError(NO_API_KEY_MESSAGE)
        self._api_key = key
        self._model = model

    def _ask(self, prompt: str, max_tokens: int, what: str) -> str:
        """One Messages API call; returns the reply text. Thread-safe: a client per call."""
        try:
            import anthropic  # lazy: keeps import and __init__ free of network/SDK needs

            client = anthropic.Anthropic(api_key=self._api_key)
            message = client.messages.create(
                model=self._model,
                max_tokens=max_tokens,
                messages=[{"role": "user", "content": prompt}],
            )
            stop_reason = getattr(message, "stop_reason", None)
            reply = "".join(
                block.text for block in message.content if getattr(block, "type", None) == "text"
            )
        except Exception as exc:
            raise ExtractionError(f"Claude request failed: {exc}") from exc
        if stop_reason == "max_tokens":
            raise ExtractionError(
                f"Claude's reply was cut off before it finished (the {what} may be too long)"
            )
        return reply

    def extract(self, text: str) -> list[Mention]:
        prompt = _PROMPT.format(categories=", ".join(CATEGORIES), review=text)
        return parse_llm_response(self._ask(prompt, MAX_TOKENS, "review"))

    def extract_batch(self, texts: list[str]) -> list[list[Mention]]:
        texts = list(texts)
        if len(texts) > _MAX_BATCH_TEXTS:
            raise InputError(f"at most {_MAX_BATCH_TEXTS} texts per batch, got {len(texts)}")
        if not texts:
            return []
        reviews = "\n\n".join(f"[Review {i}]\n{t}" for i, t in enumerate(texts, 1))
        prompt = _BATCH_PROMPT.format(categories=", ".join(CATEGORIES), reviews=reviews)
        return parse_batch_response(self._ask(prompt, MAX_TOKENS_BATCH, "batch"), len(texts))
