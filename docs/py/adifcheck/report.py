"""Shareable HTML report rendering for adifcheck.

One self-contained HTML file in the same family as blueprintcheck's
report: verdict, findings in plain words, the artefact checked, and
the date plus tool name/version that produced it. No external
resources, no scripts — the file can be saved, attached, or linked
as-is.
"""

from __future__ import annotations

import html
from datetime import datetime, timezone

_CSS = (
    "body{font:15px/1.55 -apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
    "max-width:820px;margin:24px auto;padding:0 16px;color:#1c2733}"
    "table{border-collapse:collapse;width:100%}"
    "td,th{border:1px solid #d4dde4;padding:6px 8px;text-align:left;vertical-align:top}"
    "pre{background:#f6f8fa;border:1px solid #d4dde4;border-radius:8px;padding:12px;overflow:auto;font-size:12px}"
    ".valid{color:#1d7a3a}.invalid{color:#b3261e}.cant_check{color:#9a6a00}"
    ".tag{display:inline-block;font-size:12px;font-weight:700;border-radius:4px;"
    "padding:1px 6px;color:#fff}"
    ".tag.error{background:#b3261e}.tag.warning{background:#9a6a00}"
    ".tag.info{background:#1f4e79}"
)


def _esc(value) -> str:
    return html.escape(str(value), quote=True)


def build_html_report(*, tool: str, version: str, repo_url: str,
                      verdict_label: str, verdict_class: str,
                      summary: str, findings, artefact_label: str,
                      artefact_text: str, when: str | None = None) -> str:
    """Render the shared family report.

    findings: iterable of (level, rule, message) triples; level is
    "error", "warning" or "info".
    """
    if when is None:
        when = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = "".join(
        "<tr><td><span class=\"tag {level}\">{level}</span></td>"
        "<td>{rule}</td><td>{message}</td></tr>".format(
            level=_esc(level), rule=_esc(rule), message=_esc(message))
        for level, rule, message in findings
    )
    findings_html = (
        "<table><tr><th>Level</th><th>Rule</th><th>Finding</th></tr>"
        + rows + "</table>" if rows else "<p>No findings.</p>"
    )
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{_esc(tool)} report — {_esc(verdict_label)}</title>"
        f"<style>{_CSS}</style></head><body>"
        f"<h1>{_esc(tool)} report</h1>"
        f"<p><strong>Verdict: <span class=\"{_esc(verdict_class)}\">"
        f"{_esc(verdict_label)}</span></strong></p>"
        f"<p>{_esc(summary)}</p>"
        f"<p>Produced {_esc(when)} by {_esc(tool)} { _esc(version)}. "
        "This file is self-contained: the verdict, the findings, and "
        "the artefact that was checked.</p>"
        f"<h2>Findings</h2>{findings_html}"
        f"<h2>{_esc(artefact_label)}</h2><pre>{_esc(artefact_text)}</pre>"
        f"<p>{_esc(tool)} is free and open source (MIT): {_esc(repo_url)}</p>"
        f"<p><small>Checked by <a href=\"https://raktikoo.github.io/tools/"
        f"{_esc(tool)}/\">{_esc(tool)}</a></small></p>"
        "</body></html>\n"
    )
