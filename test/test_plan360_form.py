"""
Checks the Plan 360 update form converter on small synthetic reports: which
rows get boxes, that bad files fail with a message a person can read, and
that the dialog never picks a name that would overwrite something.

Usage:
    pymupdf-venv/bin/python3 test/test_plan360_form.py
"""
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pymupdf
from plan360_form.make_fillable import convert

GREY = (0.906, 0.906, 0.906)


def report(path, rows):
    """One page of ruled rows: each row is a list of (x, text, font)."""
    doc = pymupdf.open()
    page = doc.new_page(width=792, height=612)
    y = 100
    page.draw_line((36, y), (400, y), color=GREY, width=1)
    for cells in rows:
        for x, text, font in cells:
            page.insert_text((x, y + 20), text, fontsize=9, fontname=font)
        y += 30
        page.draw_line((36, y), (400, y), color=GREY, width=1)
    doc.save(str(path))
    doc.close()


class ConvertTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def widgets(self, path):
        doc = pymupdf.open(path)
        try:
            return [w.field_name for page in doc for w in page.widgets()]
        finally:
            doc.close()

    def test_dollar_rows_get_an_updated_value_and_every_row_gets_comments(self):
        source, output = self.dir / "in.pdf", self.dir / "out.pdf"
        report(source, [
            [(40, "Cash - Savings", "helv"), (300, "$1,000", "helv")],
            [(40, "Owner:", "hebo"), (72, "Joseph Delaney", "helv")],
        ])
        pages_in, pages_out, items, amounts = convert(str(source), str(output))
        self.assertEqual((items, amounts), (2, 1))

        names = self.widgets(output)
        self.assertEqual(len([n for n in names if n.endswith("_updated")]), 1)
        self.assertEqual(len([n for n in names if n.endswith("_comments")]), 2)

    def test_empty_notices_get_no_boxes(self):
        source, output = self.dir / "in.pdf", self.dir / "out.pdf"
        report(source, [
            [(40, "Cash - Savings", "helv"), (300, "$1,000", "helv")],
            [(40, "No Expense Details have been defined", "helv")],
        ])
        _, _, items, _ = convert(str(source), str(output))
        self.assertEqual(items, 1)

    def test_a_pdf_without_line_items_is_refused(self):
        blank, output = self.dir / "blank.pdf", self.dir / "out.pdf"
        doc = pymupdf.open()
        doc.new_page()
        doc.save(str(blank))
        with self.assertRaisesRegex(ValueError, "No line items"):
            convert(str(blank), str(output))
        self.assertFalse(output.exists())

    def test_a_file_that_is_not_a_pdf_is_refused(self):
        junk, output = self.dir / "junk.pdf", self.dir / "out.pdf"
        junk.write_text("not a pdf")
        with self.assertRaisesRegex(ValueError, "read that PDF"):
            convert(str(junk), str(output))


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_output_name_never_overwrites(self):
        from gui.dialogs.plan360_form_dialog import default_output_path
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "Delaney report.pdf"
            source.write_bytes(b"")
            first = default_output_path(source)
            self.assertEqual(first.name, "Delaney report - fillable.pdf")
            first.write_bytes(b"")
            self.assertEqual(default_output_path(source).name, "Delaney report - fillable (2).pdf")


if __name__ == "__main__":
    unittest.main()
