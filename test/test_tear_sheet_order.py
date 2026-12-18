"""
Checks how account pages get their tear sheets: the laddered-income model
names on account pages ("Income Ladder (5-Year Treasury)") find the tear
sheet filed as laddered_income_5y_treasury, and accounts that have no tear
sheet (Aperio, Custom) are placed first, straight after the "By Individual
Account" title page.

Usage:
    pymupdf-venv/bin/python3 test/test_tear_sheet_order.py
"""
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pymupdf
import src.assembler as assembler


def one_page_pdf(path, text):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), text)
    doc.save(str(path))
    doc.close()


class TearSheetSlugTests(unittest.TestCase):
    def test_ordinary_models_keep_their_name(self):
        self.assertEqual(assembler.tear_sheet_slug_for_model("Balanced Income"), "balanced_income")
        self.assertEqual(assembler.tear_sheet_slug_for_model("Growth"), "growth")

    def test_ladder_models_map_to_laddered_income_files(self):
        slug = assembler.tear_sheet_slug_for_model
        self.assertEqual(slug("Income Ladder (5-Year Treasury)"), "laddered_income_5y_treasury")
        self.assertEqual(slug("Income Ladder (3-Year Corporate)"), "laddered_income_3y_corporate")
        self.assertEqual(slug("Income Ladder (7-Year Treasury)"), "laddered_income_7y_treasury")
        self.assertEqual(slug("Laddered Income (5-Year Corporate)"), "laddered_income_5y_corporate")


class AccountOrderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sheets = root / "tear_sheets"
        self.sheets.mkdir()
        self.bd2 = root / "bd2"
        self.bd2.mkdir()

        for slug in ("balanced_income", "laddered_income_5y_treasury"):
            one_page_pdf(self.sheets / f"{slug}.pdf", f"sheet {slug}")

        # Sorted order as the scanner names them: Income Ladder first, then
        # Custom, Aperio, then two Balanced Income accounts.
        accounts = [
            "Income Ladder (5-Year Treasury)",
            "Custom",
            "Aperio - Growth",
            "Balanced Income",
            "Balanced Income",
        ]
        for i, model in enumerate(accounts, start=1):
            one_page_pdf(self.bd2 / f"{i}.pdf", f"Allocation and Return - Model: {model}")

        self._saved = assembler.TEAR_SHEETS_PATH
        assembler.TEAR_SHEETS_PATH = self.sheets

    def tearDown(self):
        assembler.TEAR_SHEETS_PATH = self._saved
        self.tmp.cleanup()

    def labels(self):
        out = []
        for path in assembler.bd_folder_pages(self.bd2):
            text = pymupdf.open(path)[0].get_text().strip()
            out.append(text.replace("Allocation and Return - Model: ", "acct: "))
        return out

    def test_ladder_gets_sheet_and_unsheeted_accounts_come_first(self):
        self.assertEqual(
            self.labels(),
            [
                "acct: Custom",
                "acct: Aperio - Growth",
                "sheet laddered_income_5y_treasury",
                "acct: Income Ladder (5-Year Treasury)",
                "sheet balanced_income",
                "acct: Balanced Income",
                "acct: Balanced Income",
            ],
        )


if __name__ == "__main__":
    unittest.main()
