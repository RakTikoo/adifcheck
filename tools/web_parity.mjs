// Web parity: run the shipped browser package (docs/py/) under Pyodide
// (Node) over the same corpus as tools/web_parity_expected.py and compare
// verdict + finding sets exactly against CPython.
// Usage: PYODIDE_DIR=/path/to/node_modules/pyodide node tools/web_parity.mjs /tmp/adifcheck-expected.json
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const dir = process.env.PYODIDE_DIR;
if (!dir) { console.error("set PYODIDE_DIR to the pyodide npm package dir"); process.exit(2); }
const { loadPyodide } = await import(pathToFileURL(dir + "/pyodide.mjs").href);
const pyodide = await loadPyodide({ indexURL: dir + "/" });

pyodide.FS.mkdir("/pkg"); pyodide.FS.mkdir("/pkg/adifcheck"); pyodide.FS.mkdir("/pkg/adifcheck/data");
for (const f of ["__init__.py", "__main__.py", "cli.py", "core.py", "report.py"]) {
  pyodide.FS.writeFile("/pkg/adifcheck/" + f, readFileSync("docs/py/adifcheck/" + f, "utf8"));
}
for (const f of ["adif318.json", "eqsl.json"]) {
  pyodide.FS.writeFile("/pkg/adifcheck/data/" + f, readFileSync("docs/py/adifcheck/data/" + f, "utf8"));
}
pyodide.runPython("import sys; sys.path.insert(0, '/pkg')");

const expected = JSON.parse(readFileSync(process.argv[2], "utf8"));
let fail = 0;
for (const item of expected) {
  const bytes = new Uint8Array(readFileSync(item.file));
  pyodide.globals.set("inp", bytes); pyodide.globals.set("fname", item.file);
  const got = JSON.parse(pyodide.runPython([
    "import json",
    "from adifcheck import core",
    "try:",
    "    _p = core.parse_bytes(bytes(inp.to_py()), fname, force_adx=fname.lower().endswith('.adx'))",
    "    _fs = core.check_parsed(_p, {'lotw', 'eqsl'})",
    "    _out = {'records': len(_p.records), 'findings': [[f.record, f.severity, f.field, f.rule, f.message, f.ref, f.pack] for f in _fs]}",
    "except core.AdifError as e:",
    "    _out = {'error': str(e)}",
    "json.dumps(_out)",
  ].join("\n")));
  const want = item.error ? { error: item.error } : { records: item.records, findings: item.findings };
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    fail++; console.log("MISMATCH " + item.file);
    console.log("  cpython:", JSON.stringify(want));
    console.log("  pyodide:", JSON.stringify(got));
  }
}
console.log(`web parity: ${expected.length - fail}/${expected.length} files match`);
process.exit(fail ? 1 : 0);
