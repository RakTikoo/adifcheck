"""Generate expected checker results (CPython) for the web parity run.

Usage: python3 tools/web_parity_expected.py > /tmp/adifcheck-expected.json
The Node script tools/web_parity.mjs runs the same files through the
browser package (docs/py/, via Pyodide) and compares exactly.
The web checker runs with the LoTW and eQSL packs on, so this does too.
"""
import glob
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from adifcheck import core  # noqa: E402

files = sorted(
    glob.glob("tests/fixtures/*.adi") + glob.glob("tests/fixtures/*.adx")
    + glob.glob("examples/*.adi") + glob.glob("examples/*.adx")
)
out = []
for name in files:
    raw = Path(name).read_bytes()
    try:
        parsed = core.parse_bytes(raw, name, force_adx=name.lower().endswith(".adx"))
        findings = core.check_parsed(parsed, {"lotw", "eqsl"})
        out.append({
            "file": name, "records": len(parsed.records),
            "findings": [[f.record, f.severity, f.field, f.rule, f.message, f.ref, f.pack]
                         for f in findings],
        })
    except core.AdifError as exc:
        out.append({"file": name, "error": str(exc)})
print(json.dumps(out))
