"""Token estimate without a tokenizer (no model in the word-search path).

Deliberately on the high side: ASCII prose is ~4 characters per token, but paths, tables and code are
denser, and Cyrillic is ~2 characters per token.
"""

import math


def estimate_tokens(text: str) -> int:
    ascii_chars = sum(1 for ch in text if ch < "\x80")
    return math.ceil(ascii_chars / 3.5 + (len(text) - ascii_chars) / 2)


def cut_to_tokens(text: str, limit: int) -> str:
    """The beginning of `text` that fits `limit` tokens by the same estimate."""
    spent = 0.0
    for i, ch in enumerate(text):
        spent += 1 / 3.5 if ch < "\x80" else 0.5
        if spent > limit:
            return text[:i]
    return text
