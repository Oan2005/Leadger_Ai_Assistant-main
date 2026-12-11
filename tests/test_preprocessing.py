"""Chunk text cleanup before storage."""
import unittest

from app.RAG.ingestion.preprocessing import clean_records


class CleanRecordsTests(unittest.TestCase):
    def test_keeps_the_original_casing(self):
        self.assertEqual(clean_records("Reset MFA in SharePoint via the IT Help Desk"),
                         "Reset MFA in SharePoint via the IT Help Desk")

    def test_removes_markdown_bold_markers(self):
        self.assertEqual(clean_records("**Annual Leave**: 21 days"), "Annual Leave: 21 days")

    def test_arabic_text_is_unchanged(self):
        self.assertEqual(clean_records("الإجازة السنوية 21 يوماً"), "الإجازة السنوية 21 يوماً")


if __name__ == "__main__":
    unittest.main()
