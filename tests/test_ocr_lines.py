"""Joining Tesseract's words into lines (app/RAG/ingestion/ocr_lines.py)."""
import sys
import types
import unittest
from unittest import mock

import pandas as pd

from tests import support  # noqa: F401  (must run before any `app` import)

from app.RAG.ingestion import ocr_lines  # noqa: E402

COLUMNS = ["level", "page_num", "block_num", "par_num", "line_num", "word_num", "left", "top", "width", "height", "conf", "text"]


def words(*items):
    """(text, left, width, line) with 20 px high words."""
    return pd.DataFrame([[5, 1, 1, 1, line, i, left, line * 40, width, 20, 90.0, text]
                         for i, (text, left, width, line) in enumerate(items)], columns=COLUMNS)


class WordsToLinesTests(unittest.TestCase):
    def texts(self, *items):
        return ocr_lines.words_to_lines(words(*items))["text"].tolist()

    def test_words_of_a_line_are_joined_and_lines_stay_apart(self):
        self.assertEqual(self.texts(("Annual", 0, 60, 1), ("Leave", 66, 50, 1), ("21", 0, 20, 2), ("days", 26, 40, 2)),
                         ["Annual Leave", "21 days"])

    def test_right_to_left_words_keep_tesseracts_order(self):
        self.assertEqual(self.texts(("على", 200, 30, 1), ("21", 174, 20, 1), ("يوم", 130, 38, 1)), ["على 21 يوم"])

    def test_a_wide_gap_separates_columns_in_both_directions(self):
        self.assertEqual(self.texts(("Junior", 0, 60, 1), ("21", 200, 20, 1), ("days", 226, 40, 1)), ["Junior", "21 days"])
        self.assertEqual(self.texts(("يوم", 226, 40, 1), ("مبتدئ", 0, 60, 1)), ["يوم", "مبتدئ"])

    def test_the_box_covers_every_word(self):
        row = ocr_lines.words_to_lines(words(("b", 66, 50, 1), ("a", 0, 60, 1))).iloc[0]
        self.assertEqual((row["left"], row["top"], row["width"], row["height"]), (0, 40, 116, 20))

    def test_an_empty_page_stays_empty(self):
        result = ocr_lines.words_to_lines(words())
        self.assertEqual((len(result), list(result.columns)), (0, COLUMNS))


class InstallTests(unittest.TestCase):
    def install(self, engine):
        name = "docling.models.stages.ocr.tesseract_ocr_cli_model"
        module = types.ModuleType(name)
        module.TesseractOcrCliModel = engine
        with mock.patch.dict(sys.modules, {name: module}):
            ocr_lines.install()

    def test_the_engine_returns_lines_and_is_wrapped_once(self):
        class Engine:
            def _run_tesseract(self, filename, osd):
                return words(("Annual", 0, 60, 1), ("Leave", 66, 50, 1))

        self.install(Engine)
        wrapped = Engine._run_tesseract
        self.install(Engine)
        self.assertIs(Engine._run_tesseract, wrapped)
        self.assertEqual(Engine()._run_tesseract("page.png", None)["text"].tolist(), ["Annual Leave"])

    def test_a_changed_docling_only_logs_a_warning(self):
        with self.assertLogs("app.RAG.ingestion.ocr_lines", "WARNING"):
            self.install(type("Engine", (), {}))


if __name__ == "__main__":
    unittest.main()
