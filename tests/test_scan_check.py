"""Finding scanned pages in a PDF (app/RAG/ingestion/scan_check.py), on small real PDFs."""
import os
import tempfile
import unittest

from tests import support  # noqa: F401  (must run before any `app` import)

import pypdfium2  # noqa: E402
from PIL import Image  # noqa: E402

from app.RAG.ingestion.scan_check import scanned_page_count, scanned_pages  # noqa: E402

LONG = "Employees receive 21 days of paid leave per year, on top of public holidays."


def text_pdf(path, text):
    stream = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    body, offsets = b"%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        offsets.append(len(body))
        body += b"%d 0 obj%s endobj\n" % (number, content)
    xref = len(body)
    body += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    body += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref
    with open(path, "wb") as f:
        f.write(body)


class ScanCheckTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = lambda name: os.path.join(folder.name, name)
        self.scan, self.text = self.path("scan.pdf"), self.path("text.pdf")
        Image.new("RGB", (620, 877), "white").save(self.scan, resolution=75)
        text_pdf(self.text, LONG)

    def join(self, *files):
        out = pypdfium2.PdfDocument.new()
        for name in files:
            source = pypdfium2.PdfDocument(name)
            out.import_pages(source)
            source.close()
        out.save(self.path("joined.pdf"))
        out.close()
        return self.path("joined.pdf")

    def test_a_scan_counts_and_a_text_pdf_does_not(self):
        self.assertEqual(scanned_page_count(self.scan), 1)
        self.assertEqual(scanned_page_count(self.text), 0)

    def test_only_the_scanned_pages_of_a_mixed_file_count(self):
        joined = self.join(self.text, self.scan, self.scan)
        self.assertEqual(scanned_pages(joined), [2, 3])
        self.assertEqual(scanned_page_count(joined), 2)

    def test_a_short_page_without_pictures_is_not_a_scan(self):
        text_pdf(self.text, "Page 1")
        self.assertEqual(scanned_page_count(self.text), 0)

    def test_a_small_logo_is_not_a_scan(self):
        pdf = pypdfium2.PdfDocument(self.scan)
        page = pdf[0]
        next(iter(page.get_objects())).set_matrix(pypdfium2.PdfMatrix(100, 0, 0, 50, 20, 20))
        page.gen_content()
        pdf.save(self.path("logo.pdf"))
        pdf.close()
        self.assertEqual(scanned_page_count(self.path("logo.pdf")), 0)

    def test_the_file_extension_can_be_upper_case(self):
        os.rename(self.scan, self.path("SCAN.PDF"))
        self.assertEqual(scanned_page_count(self.path("SCAN.PDF")), 1)

    def test_other_and_broken_files_never_stop_an_upload(self):
        self.assertEqual(scanned_page_count(self.path("policy.docx")), 0)
        with open(self.path("broken.pdf"), "wb") as f:
            f.write(b"%PDF-1.4 test")
        with self.assertLogs("app.RAG.ingestion.scan_check", "WARNING"):
            self.assertEqual(scanned_page_count(self.path("broken.pdf")), 0)


if __name__ == "__main__":
    unittest.main()
