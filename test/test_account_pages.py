"""
Checks how the Black Diamond scan files its pages: overview pages go to
bd1, each account to bd2 -- and an account whose holdings run onto further
pages (which carry no "Allocation and Return" title) is joined into one
bd2 file, so it travels as a unit and is sized by its final total.

Usage:
    pymupdf-venv/bin/python3 test/test_account_pages.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import pymupdf
import src.scanner as scanner


def holdings_page(doc, names, total=None, title=None):
    """A holdings table: names down the left, values under "Value ($)".
    A final page also carries the 100.0% total row."""
    page = doc.new_page(width=792, height=612)
    if title:
        page.insert_text((30, 40), title, fontsize=12)
    page.insert_text((300, 80), "Symbol", fontsize=9)
    page.insert_text((400, 80), "Value ($)", fontsize=9)
    y = 100
    for i, name in enumerate(names):
        page.insert_text((30, y), name, fontsize=8)
        page.insert_text((400, y), f"{1000 + i}", fontsize=8)
        y += 14
    if total is not None:
        page.insert_text((400, y + 6), f"{total:,}", fontsize=8)
        page.insert_text((470, y + 6), "100.0%", fontsize=8)


def overview_page(doc, text):
    page = doc.new_page(width=792, height=612)
    page.insert_text((30, 40), text, fontsize=12)


def account_title(model, number):
    return f"Allocation and Return - Individual Accounts - Model: {model}\nXXXX{number}"


class ScanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._saved = scanner.TEMPLATE_CONFIG_PATH

    def tearDown(self):
        scanner.TEMPLATE_CONFIG_PATH = self._saved
        self.tmp.cleanup()

    def scan(self, build):
        source = self.root / "bd.pdf"
        doc = pymupdf.open()
        build(doc)
        doc.save(str(source))
        doc.close()

        out = self.root / "bd_pages"
        config = self.root / "template.json"
        config.write_text(json.dumps({"sources": {"blackdiamond_pdf": str(source), "blackdiamond_dir": str(out)}}))
        scanner.TEMPLATE_CONFIG_PATH = config
        scanner.get_bd_order(log=lambda *_: None)
        return out

    def bd2(self, out):
        """(model line, page count, total text) per bd2 file, in order."""
        result = []
        for i in range(len(list((out / "bd2").glob("*.pdf")))):
            doc = pymupdf.open(out / "bd2" / f"{i}.pdf")
            text = doc[0].get_text()
            model = next((l for l in text.split("\n") if "Model:" in l), "")
            result.append((model.split("Model:")[-1].strip(), len(doc)))
            doc.close()
        return result

    def test_continuation_pages_join_their_account(self):
        def build(doc):
            overview_page(doc, "Investment Mix by Major Category")
            overview_page(doc, "Estimated Income")
            # The big account's later pages show up ahead of its first page,
            # the way they do in a real export.
            holdings_page(doc, ["DIAGEO PLC", "DOVER CORP"])
            holdings_page(doc, ["PROGRESSIVE CORP", "ZURICH INS"], total=5_000_000)
            holdings_page(doc, ["CASH", "ABB LTD", "DAIICHI SANKYO"], title=account_title("Aperio - Growth", 5871))
            holdings_page(doc, ["CASH", "VANGUARD ETF"], total=900_000, title=account_title("Custom", 5277))

        out = self.scan(build)

        self.assertEqual(len(list((out / "bd1").glob("*.pdf"))), 2)
        # Aperio (5,000,000 by its final page) outranks Custom, and its
        # three pages are one file.
        self.assertEqual(self.bd2(out), [("Aperio - Growth", 3), ("Custom", 1)])

    def test_account_pages_are_in_order_within_the_file(self):
        def build(doc):
            overview_page(doc, "Estimated Income")
            holdings_page(doc, ["CASH", "ABB LTD", "DAIICHI SANKYO"], title=account_title("Aperio - Growth", 5871))
            holdings_page(doc, ["DIAGEO PLC", "DOVER CORP"])
            holdings_page(doc, ["PROGRESSIVE CORP", "ZURICH INS"], total=5_000_000)

        out = self.scan(build)

        doc = pymupdf.open(out / "bd2" / "0.pdf")
        self.assertEqual(len(doc), 3)
        self.assertIn("Aperio", doc[0].get_text())
        self.assertIn("DIAGEO", doc[1].get_text())
        self.assertIn("PROGRESSIVE", doc[2].get_text())
        doc.close()

    def test_complete_accounts_are_untouched(self):
        def build(doc):
            overview_page(doc, "Estimated Income")
            holdings_page(doc, ["CASH", "ABC"], total=100_000, title=account_title("Growth", 1111))
            holdings_page(doc, ["CASH", "XYZ"], total=300_000, title=account_title("Income", 2222))

        out = self.scan(build)

        self.assertEqual(self.bd2(out), [("Income", 1), ("Growth", 1)])


if __name__ == "__main__":
    unittest.main()
