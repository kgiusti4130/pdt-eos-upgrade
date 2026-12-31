"""Render an offline summary from a single trusted maintenance run."""
import argparse
import difflib
import html
import json
import os
from pathlib import Path


def render(root):
    meta = json.loads((root / "run.json").read_text())
    changing = meta["operation"] in ("upgrade", "downgrade")
    rows = []
    for host in meta["hosts"]:
        directory = root / host
        before = directory / "before"
        end = directory / ("after" if changing else "before")
        row = dict(host=host, status="incomplete", previous="", version="", counts={}, problems=[])
        rows.append(row)
        for path in sorted(directory.glob("*/report.json")):
            report = json.loads(path.read_text())
            if path.parent == before:
                row["previous"] = report["device"]["version"] if "device" in report else ""
            if path.parent == end:
                row["version"] = report.get("device", {}).get("version", "")
                row["counts"] = report["counts"]
                row["status"] = "passed" if report["ok"] else "failed"
            row["problems"].extend(f"{path.parent.name}: {p}" for p in report["problems"])
            if path.parent != before and (before / "running.cfg").is_file():
                diff = difflib.unified_diff(
                    (before / "running.cfg").read_text().splitlines(True),
                    (path.parent / "running.cfg").read_text().splitlines(True),
                    "before/running.cfg", path.parent.name + "/running.cfg",
                )
                (path.parent / "running.diff").write_text("".join(diff))
        if row["problems"]:
            row["status"] = "failed"
    summary = {**meta, "checks": rows}
    (root / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    table = []
    for row in rows:
        values = (row["host"], row["previous"], row["version"], row["status"],
                  ", ".join(f"{k} {v}" for k, v in row["counts"].items()), "\n".join(row["problems"]))
        table.append("<tr>" + "".join(f"<td>{html.escape(v)}</td>" for v in values) + "</tr>")
    title = html.escape(f"EOS {meta['operation']} checks · {root.name}")
    (root / "report.html").write_text(f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>{title}</title>
<style>body{{font:16px system-ui;color:#163044;margin:4%}}table{{border-collapse:collapse}}
td,th{{text-align:left;padding:12px;border-bottom:1px solid #aac;white-space:pre-line}}
th{{background:#163044;color:white}}</style>
<h1>{title}</h1>
<p>Snapshot checks only. Confirm completion in the Ansible recap.</p>
<table><tr><th>Switch</th><th>Before</th><th>Observed</th><th>Checks</th><th>Counts</th><th>Problems</th></tr>
{''.join(table)}</table></html>
""")
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    os.umask(0o077)
    render(parser.parse_args().directory)
