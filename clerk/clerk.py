#!/usr/bin/env python3
"""The Clerk - the Examiners' second room.

No model, no network. The Clerk never reads a claim's answer from the Examiner
on trust: it re-opens every cited file, checks every quoted line verbatim, and
runs the claim sheet's own machine checks. A verdict that cannot pass the gate
is downgraded to CANNOT-VERIFY. Exit 0 = every row passed; exit 2 = findings.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

VERDICTS = ("CONFIRMED", "REFUTED", "CANNOT-VERIFY")
MIN_QUOTE = 6


def squash(text):
    return re.sub(r"\s+", " ", str(text)).strip()


def load_verdicts(verdicts_dir):
    """Read every *.json in verdicts_dir. Returns (by_claim, problems)."""
    by_claim, problems = {}, []
    vdir = Path(verdicts_dir)
    if not vdir.is_dir():
        return by_claim, [("", "NO-VERDICTS-DIR", f"no verdicts directory at {vdir}")]
    for f in sorted(vdir.glob("*.json")):
        try:
            row = json.loads(f.read_text(encoding="utf-8"))
        except Exception as exc:
            problems.append((f.stem, "SCHEMA-INVALID", f"{f.name} is not JSON: {exc}"))
            continue
        if not isinstance(row, dict) or not isinstance(row.get("claim_id"), str):
            problems.append((f.stem, "SCHEMA-INVALID", f"{f.name} has no string claim_id"))
            continue
        cid = row["claim_id"]
        if cid in by_claim:
            problems.append((cid, "DUPLICATE-VERDICT", f"more than one verdict file for {cid}"))
            continue
        by_claim[cid] = row
    return by_claim, problems


def check_cite(estate, ev):
    """Verify one evidence entry against the estate. Returns (ok, why)."""
    if not isinstance(ev, dict):
        return False, "evidence entry is not an object"
    path, line, quote = ev.get("path"), ev.get("line"), ev.get("quote")
    if not isinstance(path, str) or not path:
        return False, "evidence.path missing"
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts:
        return False, f"path escapes the estate: {path}"
    target = estate / rel
    try:
        target.resolve().relative_to(estate.resolve())
    except ValueError:
        return False, f"path escapes the estate: {path}"
    if not target.is_file():
        return False, f"no such file in the estate: {path}"
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        return False, f"line must be a positive integer, got {line!r}"
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    if line > len(lines):
        return False, f"line {line} is past the end of {path} ({len(lines)} lines)"
    if not isinstance(quote, str) or len(squash(quote)) < MIN_QUOTE:
        return False, "evidence.quote missing or too short to mean anything"
    if squash(quote) not in squash(lines[line - 1]):
        return False, f"quote is not on {path}:{line}"
    return True, ""


def run_check(estate, check):
    """Run a claim sheet machine check. Returns (verdict, detail) or None."""
    if not isinstance(check, dict):
        return None
    kind = check.get("type")
    if kind == "receipt_exists":
        rid = str(check.get("receipt_id", ""))
        ledger = estate / "ledger" / "receipts.jsonl"
        if not ledger.is_file():
            return None
        for raw in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(raw)
            except Exception:
                continue
            if isinstance(row, dict) and str(row.get("id")) == rid:
                return "CONFIRMED", f"ledger contains receipt {rid}"
        return "REFUTED", f"ledger contains no receipt {rid}"
    if kind == "receipt_covers_file":
        try:
            receipt = json.loads((estate / check["receipt"]).read_text(encoding="utf-8"))
            want = receipt["files"][check["file"]]["sha256"]
            got = hashlib.sha256((estate / check["file"]).read_bytes()).hexdigest()
        except Exception:
            return None
        if want == got:
            return "CONFIRMED", f"sha256 matches ({got[:12]}...)"
        return "REFUTED", f"file sha256 {got[:12]}... does not match receipt {want[:12]}..."
    return None


def evaluate(estate_dir, verdicts_dir, out_path=None):
    """Run the gate. Returns (rows, findings, exit_code)."""
    estate = Path(estate_dir)
    sheet = json.loads((estate / "claim_sheet.json").read_text(encoding="utf-8"))
    by_claim, findings = load_verdicts(verdicts_dir)
    rows = []
    for claim in sheet["claims"]:
        cid, text, check = claim["id"], claim["claim"], claim.get("check")
        raw = by_claim.get(cid)
        verdict, note, evs, origin, row_ok = None, "", [], "examiner", True
        if raw is None:
            findings.append((cid, "VERDICT-MISSING", "no verdict was written for this claim"))
            row_ok = False
        else:
            if raw.get("claim_id") != cid:
                findings.append((cid, "SCHEMA-INVALID", "claim_id does not match this claim"))
                row_ok = False
            v = raw.get("verdict")
            if v not in VERDICTS:
                findings.append((cid, "SCHEMA-INVALID", f"verdict {v!r} is not one of {VERDICTS}"))
                row_ok = False
            else:
                verdict = v
            note = str(raw.get("note", ""))[:400]
            evs = raw.get("evidence") or []
            if not isinstance(evs, list):
                findings.append((cid, "SCHEMA-INVALID", "evidence is not a list"))
                evs, row_ok = [], False
            for ev in evs:
                ok, why = check_cite(estate, ev)
                if not ok:
                    findings.append((cid, "CITE-INVALID", why))
                    row_ok = False
            if verdict in ("CONFIRMED", "REFUTED") and not evs:
                findings.append((cid, "NO-EVIDENCE", f"{verdict} was claimed with no evidence entry"))
                row_ok = False
        # The Clerk's own check on typed claims - independent of the Examiner.
        truth = run_check(estate, check) if check else None
        if not row_ok:
            final, origin = "CANNOT-VERIFY", "gate"
        elif truth is not None and verdict != truth[0]:
            findings.append((cid, "CHECK-CORRECTED",
                             f"examiner said {verdict}; the check on the estate says {truth[0]} ({truth[1]})"))
            final, origin = truth[0], "clerk check"
        else:
            final = verdict
            if truth is not None:
                origin = "examiner + check"
        rows.append({"id": cid, "claim": text, "verdict": final, "evidence": evs,
                     "note": note, "origin": origin, "check": truth[1] if truth else ""})
    if out_path:
        Path(out_path).write_text(render(rows, findings, sheet), encoding="utf-8")
    return rows, findings, (0 if not findings else 2)


def cite_line(ev):
    return f'{ev.get("path")}:{ev.get("line")} "{squash(ev.get("quote", ""))}"'


def render(rows, findings, sheet):
    out = [f'# The Examiners - answer', "", f'Claim sheet: {sheet.get("sheet", "")} (issued {sheet.get("issued", "")})', ""]
    out += ["| Claim | Verdict | Evidence | Note |", "| --- | --- | --- | --- |"]
    for r in rows:
        evid = "<br>".join(cite_line(e) for e in r["evidence"]) or "-"
        out.append(f'| **{r["id"]}** {r["claim"]} | **{r["verdict"]}** | {evid} | {r["note"]} |')
    out += ["", f'Findings: {len(findings)}']
    if findings:
        out.append("")
        for cid, kind, detail in findings:
            out.append(f"- {cid} {kind}: {detail}")
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="The Examiners - Clerk gate")
    ap.add_argument("--estate", required=True, help="estate directory (holds claim_sheet.json)")
    ap.add_argument("--verdicts", required=True, help="directory of Examiner verdict JSON files")
    ap.add_argument("--out", help="write the answer markdown here")
    args = ap.parse_args(argv)
    rows, findings, code = evaluate(args.estate, args.verdicts, args.out)
    for r in rows:
        print(f'{r["id"]} {r["verdict"]}')
    print(f"findings: {len(findings)}")
    for cid, kind, detail in findings:
        print(f"  {cid} {kind}: {detail}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
