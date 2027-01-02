"""Command-line interface for adifcheck.

Usage:
  adifcheck FILE_OR_DIR [FILE_OR_DIR ...] [--lotw] [--eqsl] [--strict] [--json]
  adifcheck - [--lotw] [--eqsl] [--strict] [--json]   # read stdin

A directory argument checks every .adi and .adx file directly inside it
(not recursive), in sorted filename order, skipping hidden files.

Exit codes: 0 = no errors (warnings allowed unless --strict),
1 = errors found, 2 = a file could not be read at all.
User-facing failures are one-line messages, never tracebacks.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__, core
from .core import AdifError
from .report import build_html_report


def build_parser():
    parser = argparse.ArgumentParser(
        prog="adifcheck",
        description="Check an ADIF (.adi/.adx) ham-radio log's contents "
                    "against the ADIF 3.1.8 specification — the values "
                    "that get logs rejected — before you upload it.")
    parser.add_argument("files", nargs="+", help="ADIF files or directories "
                        "of .adi/.adx logs to check; '-' reads the log from "
                        "standard input")
    parser.add_argument("--lotw", action="store_true",
                        help="also apply the LoTW rule pack (documented "
                             "behaviour: minimum fields, satellite "
                             "pairing, duplicates become findings)")
    parser.add_argument("--eqsl", action="store_true",
                        help="also apply the eQSL rule pack (eQSL's "
                             "published content spec: its own mode/band "
                             "tables and field-length limits)")
    parser.add_argument("--strict", action="store_true",
                        help="treat warnings as failures too")
    parser.add_argument("--json", action="store_true",
                        help="print findings as JSON")
    parser.add_argument("--report-html", metavar="PATH",
                        help="also write one self-contained shareable "
                             "HTML report page to PATH")
    return parser


def read_stdin():
    try:
        return sys.stdin.buffer.read()
    except (OSError, AttributeError) as exc:
        raise AdifError(f"could not read standard input: {exc}")


def expand_inputs(files):
    """Turn directory arguments into (path, error) pairs for their logs.

    A directory yields its .adi/.adx files directly inside it, sorted by
    filename, with hidden files skipped. A directory with no logs yields
    one error instead.
    """
    expanded = []
    for path in files:
        if path != "-" and os.path.isdir(path):
            names = sorted(
                name for name in os.listdir(path)
                if not name.startswith(".")
                and os.path.splitext(name)[1].lower() in (".adi", ".adx")
                and os.path.isfile(os.path.join(path, name)))
            if not names:
                expanded.append(
                    (path, f"no .adi or .adx files in directory: {path}"))
                continue
            for name in names:
                expanded.append((os.path.join(path, name), None))
        else:
            expanded.append((path, None))
    return expanded


def check_one(path, packs):
    if path == "-":
        parsed = core.parse_bytes(read_stdin(), "(stdin)")
    else:
        parsed = core.parse_file(path)
    findings = core.check_parsed(parsed, packs)
    labels = {rec.number: core.record_label(rec) for rec in parsed.records}
    return parsed, findings, labels


def main(argv=None):
    try:
        return _main(argv)
    except BrokenPipeError:
        # output piped into a command that closed early (e.g. `| head`):
        # exit quietly instead of printing a traceback
        try:
            sys.stdout.close()
        except Exception:
            pass
        return 0


def _main(argv=None):
    args = build_parser().parse_args(argv)
    packs = set()
    if args.lotw:
        packs.add("lotw")
    if args.eqsl:
        packs.add("eqsl")

    worst = 0
    json_out = []
    report_files = []
    for path, problem in expand_inputs(args.files):
        shown = "(stdin)" if path == "-" else path
        if problem is not None:
            if args.json:
                json_out.append({"file": shown, "error": problem})
            else:
                print(f"error: {problem}", file=sys.stderr)
            worst = 2
            continue
        try:
            parsed, findings, labels = check_one(path, packs)
        except AdifError as exc:
            if args.json:
                json_out.append({"file": shown, "error": str(exc)})
            else:
                print(f"error: {exc}", file=sys.stderr)
            worst = 2
            continue
        errors = [f for f in findings if f.severity == "error"]
        warnings = [f for f in findings if f.severity == "warning"]
        report_files.append((shown, parsed, findings, labels))
        if errors or (args.strict and warnings):
            worst = max(worst, 1)
        if args.json:
            json_out.append({
                "file": shown,
                "records": len(parsed.records),
                "errors": len(errors),
                "warnings": len(warnings),
                "findings": [
                    {"record": f.record, "severity": f.severity,
                     "field": f.field, "rule": f.rule,
                     "message": f.message, "ref": f.ref, "pack": f.pack}
                    for f in findings
                ],
            })
            continue
        print(f"{shown}: {len(parsed.records)} records, "
              f"{len(errors)} errors, {len(warnings)} warnings")
        for f in findings:
            print(f.line(labels.get(f.record, "")))
        if errors:
            print(f"result: FAIL — {len(errors)} error(s) that will "
                  f"cause rejections or dropped records")
        elif warnings:
            print("result: no errors; warnings above are worth a look")
        else:
            print("result: clean — no findings")
    if args.json:
        print(json.dumps(json_out, indent=1))
    if getattr(args, "report_html", None):
        all_findings = []
        artefact_parts = []
        total_records = total_errors = total_warnings = 0
        for shown, parsed, findings, labels in report_files:
            total_records += len(parsed.records)
            total_errors += sum(1 for f in findings if f.severity == "error")
            total_warnings += sum(1 for f in findings if f.severity == "warning")
            for f in findings:
                where = f"record {f.record}" if f.record else "header/file"
                label = labels.get(f.record, "")
                if label:
                    where += f" ({label})"
                fld = f"{f.field}: " if f.field else ""
                all_findings.append((f.severity, f.rule,
                                     f"{shown} — {where}: {fld}{f.message} [{f.ref}]"))
            try:
                with open(shown, encoding="utf-8", errors="replace") as fh:
                    artefact_parts.append(f"--- {shown} ---\n" + fh.read(20000))
            except OSError:
                artefact_parts.append(f"--- {shown} ---\n(could not re-read)")
        page = build_html_report(
            tool="adifcheck", version=__version__,
            repo_url="https://github.com/RakTikoo/adifcheck",
            verdict_label="FAIL" if total_errors else "PASS",
            verdict_class="invalid" if total_errors else "valid",
            summary=(f"Checked {len(report_files)} file(s), {total_records} "
                     f"records: {total_errors} error(s), {total_warnings} "
                     f"warning(s)."),
            findings=all_findings,
            artefact_label="Log(s) checked",
            artefact_text="\n\n".join(artefact_parts))
        try:
            with open(args.report_html, "w", encoding="utf-8") as fh:
                fh.write(page)
            print(f"HTML report: {args.report_html}")
        except OSError as exc:
            print(f"error: could not write HTML report: {exc}", file=sys.stderr)
            return 2
    return worst


if __name__ == "__main__":
    sys.exit(main())
