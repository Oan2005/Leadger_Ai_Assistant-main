"""
ocr_lines
=========

Gives Docling the text of a scanned page line by line instead of word by word.

Docling's Tesseract engine passes on single words and rebuilds the reading order from their positions.
That scrambles right-to-left text: in a policy with English on the left and Arabic on the right, the
Arabic came out as loose words, with every number cut off from what it counts. Tesseract itself already
knows which words form a line and in which order, so its words are joined here before Docling gets them.
"""
import functools
import logging

import pandas as pd

logger = logging.getLogger(__name__)

# A gap wider than this many line heights ends the piece: table columns and side-by-side languages stay
# apart, so Docling can still recognise the columns.
_MAX_GAP = 1.5


def _merge(words: list[dict]) -> dict:
    left = min(w["left"] for w in words)
    top = min(w["top"] for w in words)
    return {
        **words[0],
        "left": left,
        "top": top,
        "width": max(w["left"] + w["width"] for w in words) - left,
        "height": max(w["top"] + w["height"] for w in words) - top,
        "conf": sum(w["conf"] for w in words) / len(words),
        "text": " ".join(str(w["text"]) for w in words),
    }


def words_to_lines(words: pd.DataFrame) -> pd.DataFrame:
    """Tesseract's TSV words, joined into one row per line (or per column of a line)."""
    pieces = []
    for _, line in words.groupby(["page_num", "block_num", "par_num", "line_num"], sort=False):
        rows = line.to_dict("records")
        height = line["height"].median()
        piece = [rows[0]]
        for previous, word in zip(rows, rows[1:]):
            # Works in both directions: Arabic words follow each other from right to left.
            gap = max(previous["left"], word["left"]) - min(previous["left"] + previous["width"], word["left"] + word["width"])
            if gap > _MAX_GAP * height:
                pieces.append(_merge(piece))
                piece = []
            piece.append(word)
        pieces.append(_merge(piece))
    return pd.DataFrame(pieces, columns=words.columns)


def install() -> None:
    """Makes Docling's Tesseract engine use words_to_lines. Safe to call more than once."""
    from docling.models.stages.ocr.tesseract_ocr_cli_model import TesseractOcrCliModel

    original = getattr(TesseractOcrCliModel, "_run_tesseract", None)
    if original is None:  # an internal method of Docling, which an upgrade may rename
        logger.warning("Docling's Tesseract engine has changed: scanned Arabic columns may come out scrambled")
        return
    if getattr(original, "joins_lines", False):
        return

    @functools.wraps(original)
    def run_tesseract(self, *args, **kwargs):
        return words_to_lines(original(self, *args, **kwargs))

    run_tesseract.joins_lines = True
    TesseractOcrCliModel._run_tesseract = run_tesseract
