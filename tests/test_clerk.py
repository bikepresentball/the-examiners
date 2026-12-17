#!/usr/bin/env python3
"""Tests for the Clerk gate. No OpenClaw, no OpenShell, no network needed."""
import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
spec = importlib.util.spec_from_file_location("clerk", REPO / "clerk" / "clerk.py")
clerk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clerk)


def write_verdict(vdir, cid, verdict, evidence, note="test note"):
    (Path(vdir) / f"{cid}.json").write_text(json.dumps({
        "claim_id": cid, "verdict": verdict, "evidence": evidence, "note": note}))


def clean_sheet(vdir):
    write_verdict(vdir, "C1", "CONFIRMED", [{"path": "notes/changelog.md", "line": 7, "quote": "invoice rounding fix (#182)"}])
    write_verdict(vdir, "C2", "CONFIRMED", [{"path": "docs/vendor_quote.md", "line": 5, "quote": "Hard cap: $2,400 per incident, no overage."}])
    write_verdict(vdir, "C3", "REFUTED", [
        {"path": "ledger/receipts.jsonl", "line": 2, "quote": '"id":"R-1042"'},
        {"path": "ledger/receipts.jsonl", "line": 3, "quote": '"id":"R-1044"'}])
    write_verdict(vdir, "C4", "REFUTED", [{"path": "tests/test_discount.py", "line": 8, "quote": "assert apply_discount(1000, 10) == 901"}])
    write_verdict(vdir, "C5", "CONFIRMED", [
        {"path": "ledger/receipts.jsonl", "line": 2, "quote": "received restock box A-17 from Cobalt Supply"},
        {"path": "ledger/receipts.jsonl", "line": 4, "quote": "received restock box B-04 from Cobalt Supply"}])
    write_verdict(vdir, "C6", "CANNOT-VERIFY", [{"path": "docs/vendor_quote.md", "line": 6, "quote": "Credits: outage credits require a written approval receipt in the ledger."}])


class ClerkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.estate = self.tmp / "estate"
        shutil.copytree(REPO / "sandbox" / "estate", self.estate)
        self.vdir = self.tmp / "verdicts"
        self.vdir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_gate(self):
        return clerk.evaluate(self.estate, self.vdir)

    def test_clean_sheet_passes(self):
        clean_sheet(self.vdir)
        rows, findings, code = self.run_gate()
        self.assertEqual(findings, [])
        self.assertEqual(code, 0)
        self.assertEqual({r["id"]: r["verdict"] for r in rows},
                         {"C1": "CONFIRMED", "C2": "CONFIRMED", "C3": "REFUTED",
                          "C4": "REFUTED", "C5": "CONFIRMED", "C6": "CANNOT-VERIFY"})

    def test_fabricated_quote_is_downgraded(self):
        clean_sheet(self.vdir)
        write_verdict(self.vdir, "C1", "CONFIRMED", [{"path": "notes/changelog.md", "line": 7, "quote": "invoice rounding fix (#999)"}])
        rows, findings, code = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C1"], "CANNOT-VERIFY")
        self.assertIn("CITE-INVALID", [k for _, k, _ in findings])
        self.assertEqual(code, 2)

    def test_line_out_of_range_is_downgraded(self):
        clean_sheet(self.vdir)
        write_verdict(self.vdir, "C2", "CONFIRMED", [{"path": "docs/vendor_quote.md", "line": 99, "quote": "Hard cap: $2,400"}])
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C2"], "CANNOT-VERIFY")
        self.assertIn("CITE-INVALID", [k for _, k, _ in findings])

    def test_path_escape_is_rejected(self):
        clean_sheet(self.vdir)
        (self.tmp / "outside.txt").write_text("secret line\n")
        write_verdict(self.vdir, "C1", "CONFIRMED", [{"path": "../outside.txt", "line": 1, "quote": "secret line"}])
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C1"], "CANNOT-VERIFY")
        self.assertIn("path escapes the estate", " ".join(d for _, _, d in findings))

    def test_missing_verdict_is_cannot_verify(self):
        clean_sheet(self.vdir)
        (self.vdir / "C5.json").unlink()
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C5"], "CANNOT-VERIFY")
        self.assertIn("VERDICT-MISSING", [k for _, k, _ in findings])

    def test_clerk_overrules_a_contradicted_check(self):
        clean_sheet(self.vdir)
        # Examiner says CONFIRMED for the missing receipt and cites real lines.
        write_verdict(self.vdir, "C3", "CONFIRMED", [
            {"path": "ledger/receipts.jsonl", "line": 2, "quote": '"id":"R-1042"'}])
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C3"], "REFUTED")
        self.assertIn("CHECK-CORRECTED", [k for _, k, _ in findings])

    def test_hash_check_overrules(self):
        clean_sheet(self.vdir)
        write_verdict(self.vdir, "C4", "CONFIRMED", [{"path": "tests/test_discount.py", "line": 1, "quote": "tests/test_discount.py - Silverpine Workshop"}])
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C4"], "REFUTED")
        self.assertIn("CHECK-CORRECTED", [k for _, k, _ in findings])

    def test_confirmed_without_evidence_is_downgraded(self):
        clean_sheet(self.vdir)
        write_verdict(self.vdir, "C1", "CONFIRMED", [])
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C1"], "CANNOT-VERIFY")
        self.assertIn("NO-EVIDENCE", [k for _, k, _ in findings])

    def test_bad_schema_is_downgraded(self):
        clean_sheet(self.vdir)
        (self.vdir / "C1.json").write_text("not json at all")
        rows, findings, _ = self.run_gate()
        self.assertEqual({r["id"]: r["verdict"] for r in rows}["C1"], "CANNOT-VERIFY")
        self.assertIn("SCHEMA-INVALID", [k for _, k, _ in findings])

    def test_answer_markdown_written(self):
        clean_sheet(self.vdir)
        out = self.tmp / "answer.md"
        clerk.evaluate(self.estate, self.vdir, out)
        text = out.read_text()
        self.assertIn("**C3**", text)
        self.assertIn("Findings: 0", text)


if __name__ == "__main__":
    unittest.main()
