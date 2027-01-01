"""Pick a light model from what a provider really offers.

Some side work (rewording a thought for the person who watches) does not need
the model that does the thinking. There is no fixed list of makers here: a
provider may be one maker or a platform with hundreds of little-known models,
so the choice reads the provider's own model list. The name decides first
("flash", "mini", "haiku", "lite", "8b" ...), then the price, if known.
"""

from __future__ import annotations

import re
from typing import Optional

from .models import ProviderRecord

_TINY = frozenset({"nano", "micro", "lite", "tiny"})
_LIGHT = frozenset({
    "haiku", "luna", "mini", "flash", "small", "instant", "air", "turbo",
})
_MIDDLE = frozenset({"sonnet", "medium", "plus", "sol", "terra"})
_LARGE = frozenset({
    "opus", "fable", "mythos", "astra", "pro", "ultra", "large", "max", "prime",
})
# Models for something else than a conversation.
_NOT_CHAT = frozenset({
    "embed", "embedding", "embeddings", "rerank", "reranker", "tts", "stt",
    "whisper", "asr", "speech", "audio", "voice", "realtime", "live", "image",
    "images", "imagen", "video", "veo", "music", "ocr", "moderation", "guard",
    "safeguard", "transcribe", "translate", "search",
})
_SPLIT = re.compile(r"[^a-z0-9.]+")
_BILLIONS = re.compile(r"^e?(\d+)b$")
_VERSION = re.compile(r"^[a-z]?(\d{1,2}(?:\.\d{1,2})?)$")

# Without a telling name a model counts as light when its output costs at most
# this share of what the agent's own model costs.
_CHEAP_SHARE = 0.34


def _words(model_id: str) -> list[str]:
    return [w for w in _SPLIT.split(model_id.lower()) if w]


def _maker(model_id: str) -> str:
    """``author`` of ``author/model``, else the first letters of the name."""
    name = model_id.lower()
    if "/" in name:
        return name.rsplit("/", 2)[-2]
    match = re.match(r"[a-z]+", name)
    return match.group(0) if match else name


def model_words(model_id: str) -> set[str]:
    """The words of a model name, lower case."""
    return set(_words(model_id))


def model_maker(model_id: str) -> str:
    return _maker(model_id)


def name_size(model_id: str) -> Optional[int]:
    """Size class as the name tells it: 0 (lightest) to 3, None if it does not.

    The Orbit view of the frontend draws its strands by the same words.
    """
    words = set(_words(model_id.rsplit("/", 1)[-1]))
    for size, known in ((0, _TINY), (1, _LIGHT), (3, _LARGE), (2, _MIDDLE)):
        if words & known:
            return size
    billions = [int(m.group(1)) for m in map(_BILLIONS.match, sorted(words)) if m]
    if not billions:
        return None
    most = max(billions)
    return 0 if most <= 4 else 1 if most <= 14 else 2 if most < 200 else 3


def is_light(model_id: str) -> bool:
    """True when the name says that the model is a small, fast one."""
    words = _words(model_id.rsplit("/", 1)[-1])
    sizes = [int(m.group(1)) for m in map(_BILLIONS.match, words) if m]
    if sizes:
        # Below about 5 billion parameters plain wording gets unreliable.
        return 4 < max(sizes) <= 14
    return any(w in _LIGHT or w in _TINY for w in words)


def _is_chat(model_id: str) -> bool:
    # Free variants often keep what is sent to them, so they are never picked
    # on the user's behalf.
    if model_id.lower().endswith(":free"):
        return False
    return not any(w in _NOT_CHAT for w in _words(model_id))


def _price(provider: ProviderRecord, model_id: str) -> Optional[float]:
    """USD per million tokens in and out together; None when unknown."""
    entry = (provider.model_pricing or {}).get(model_id)
    if not isinstance(entry, dict):
        return None
    try:
        total = float(entry.get("input") or 0) + float(entry.get("output") or 0)
    except (TypeError, ValueError):
        return None
    return total if total > 0 else None


def _version(model_id: str) -> float:
    for word in _words(model_id.rsplit("/", 1)[-1]):
        match = _VERSION.match(word)
        if match:
            return float(match.group(1))
    return 0.0


def light_models(provider: ProviderRecord, current: str = "") -> list[str]:
    """Light models of ``provider``, the most suitable first.

    Models by the maker of ``current`` come first, then the cheaper ones, then
    the newer ones. Empty when the provider has nothing light.
    """
    offered = [m for m in (provider.models or {}) if _is_chat(m)]
    found = [m for m in offered if is_light(m)]
    if not found:
        own = _price(provider, current)
        if own is not None:
            found = [
                m for m in offered
                if (_price(provider, m) or own) <= own * _CHEAP_SHARE
            ]
    maker = _maker(current) if current else ""

    def order(model_id: str) -> tuple:
        price = _price(provider, model_id)
        return (
            _maker(model_id) != maker,
            price is None,
            price or 0.0,
            -_version(model_id),
            model_id,
        )

    return sorted(found, key=order)
