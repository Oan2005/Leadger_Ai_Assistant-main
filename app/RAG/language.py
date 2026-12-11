"""
language
========

Decides which language to reply in: Arabic when the question is written mostly in Arabic script,
English otherwise. Deterministic and instant, so it can pick the canned replies, tell the LLM which
language to answer in, and keep cached answers apart per language.

Why the cache needs it: BAAI/bge-m3 embeds a question and its translation close together (7 of 64
Arabic/English test pairs scored above the 0.93 semantic-cache threshold), so without this an
Arabic question could be served a cached English answer.
"""
import re

ARABIC = "ar"
ENGLISH = "en"

_ARABIC_LETTERS = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
_LATIN_LETTERS = re.compile(r"[A-Za-z]")

NAMES = {ARABIC: "Arabic", ENGLISH: "English"}


def reply_language(text: str) -> str:
    """ARABIC when Arabic words outnumber Latin-script ones, else ENGLISH. Counts words, not
    letters, so long product names don't outweigh the sentence: "ما الفرق بين OneDrive و
    SharePoint؟" has more Latin letters but 4 Arabic words to 2, and is Arabic."""
    words = (text or "").split()
    arabic = sum(1 for w in words if _ARABIC_LETTERS.search(w))
    latin = sum(1 for w in words if _LATIN_LETTERS.search(w) and not _ARABIC_LETTERS.search(w))
    return ARABIC if arabic > latin else ENGLISH
