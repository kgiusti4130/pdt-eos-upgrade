"""Render an offline summary from a single trusted maintenance run."""
import argparse
from datetime import datetime, timezone
import difflib
import hashlib
import html
import json
import os
from pathlib import Path
import stat


LABELS = {
    "device": "Switch identity and EOS version",
    "boot": "Boot image",
    "configuration": "Running and startup configurations",
    "mlag": "MLAG health and peer identity",
    "interfaces": "Interface status",
    "port_channels": "Port channels and members",
    "routes": "IPv4 routes and next hops",
    "routes6": "IPv6 routes and next hops",
    "bgp": "BGP sessions",
    "ospf": "OSPFv2 adjacencies",
    "environment": "Temperature, cooling and power",
}


def backup_errors(directory, baseline):
    """Read back private copies and compare with the original EOS responses."""
    errors = []
    for name in ("running", "startup", "boot"):
        path = directory / f"{name}.cfg"
        expected = baseline.get("backup_sha256", {}).get(name)
        try:
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode) or stat.S_IMODE(mode) != 0o600:
                errors.append(f"{path.name} must be a regular file with mode 0600")
                continue
            data = path.read_bytes()
        except OSError:
            errors.append(f"{path.name} missing or unreadable")
            continue
        if not data.strip() or not expected or hashlib.sha256(data).hexdigest() != expected:
            errors.append(f"{path.name} empty or unverified")
    return errors


def verify_backups(root):
    meta = json.loads((root / "run.json").read_text())
    errors = []
    for host in meta["hosts"]:
        directory = root / host / "before"
        baseline = json.loads((directory / "report.json").read_text())
        errors.extend(f"{host} {problem}" for problem in backup_errors(directory, baseline))
    if errors:
        raise SystemExit("Backup verification failed. " + ". ".join(errors))


def safe_text(value):
    return html.escape(" ".join(str(value).split())).replace("|", "&#124;").replace("`", "&#96;")


def check_result(snapshot, key):
    if key not in snapshot.get("checks", {}):
        return "—"
    result = "PASS" if snapshot["checks"][key] else "**FAIL**"
    if key == "mlag":
        mlag = snapshot.get("mlag")
        return result + (f" · {mlag['active_full']} active-full" if mlag else " · standalone")
    if key == "boot":
        return f"{result} · {safe_text(snapshot['boot'])}"
    if key in snapshot["counts"] and key != "environment":
        result += f" · {snapshot['counts'][key]}"
    return result


def switch_details(row, before, after, recovery, phases):
    host = row["host"]
    observed = after or recovery
    heading = "Recovery" if recovery and not after else "After"
    lines = [f"## {host}", "", f"| Check | Before | {heading} |", "| --- | --- | --- |"]
    for key, label in LABELS.items():
        if key in before.get("checks", {}) or key in observed.get("checks", {}):
            lines.append(f"| {label} | {check_result(before, key)} | {check_result(observed, key)} |")
    lines.append("")
    if phases.get(f"ready-{host}") == "PASS":
        lines.extend(["The staged image passed checksum and flash space checks before reload.", ""])
    if not after:
        lines.extend(["**Final verification incomplete.** No final snapshot was saved.", ""])
    elif row["status"] == "passed":
        lines.extend(["All tracked operational values matched the baseline.", ""])
    def phase_order(phase):
        if phase in ("before", "after"):
            return (0 if phase == "before" else 2, "", False)
        kind, _, switch = phase.partition("-")
        return (1, switch, kind == "recovered")

    for phase in sorted(phases, key=phase_order):
        status = phases[phase]
        lines.append(f"- [{phase}]({host}/{phase}/report.json) · {status}")
    if row["problems"]:
        lines.extend(["", "**Findings**", ""])
        lines.extend(f"- {safe_text(problem)}" for problem in row["problems"])
    lines.append("")
    return lines


def write_markdown(root, summary, details):
    # Keep a stable filename when regenerating the report for the same run.
    try:
        started = datetime.strptime(root.name.split("-")[0], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        started = datetime.fromtimestamp((root / "run.json").stat().st_mtime, timezone.utc)
    path = root / f"{summary['operation']}-{started:%Y%m%dT%H%M%SZ}.md"
    rows = summary["checks"]
    failed = summary.get("failed_task") or any(row["status"] == "failed" for row in rows)
    passed = sum(row["status"] == "passed" for row in rows)
    outcome = "FAILED" if failed else "PASSED" if rows and passed == len(rows) else "INCOMPLETE"
    lines = [
        f"# EOS {summary['operation']} · {outcome}", "",
        f"**Started** {started:%Y-%m-%d %H:%M:%S} UTC  ",
        f"**Generated** {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S} UTC  ",
        f"**Target** {safe_text(summary['target'])} · **Switches verified** {passed} of {len(rows)}", "",
    ]
    if summary.get("failed_task"):
        lines.extend([f"**Stopped during** {safe_text(summary['failed_task'])}", ""])
    lines.extend(["| Switch | EOS before | EOS after | Config backups | Result |", "| --- | --- | --- | --- | --- |"])
    for row in rows:
        result = row["status"].upper()
        if result == "PASSED" and row["previous"] == row["version"]:
            result += " · already current"
        lines.append(f"| {row['host']} | {safe_text(row['previous']) or '—'} | {safe_text(row['version']) or '—'} "
                     f"| {row['backups']} | {result} |")
    lines.extend(["", "Backups cover running, startup and boot configurations. "
                  "Counts show the number of items checked. A dash means no result was recorded.", ""])
    path.write_text("\n".join(lines + details), encoding="utf-8")
    path.chmod(0o600)
    return path


def render(root):
    meta = json.loads((root / "run.json").read_text())
    changing = meta["operation"] in ("upgrade", "downgrade")
    rows = []
    details = []
    if (root / "failure.json").is_file():
        meta["failed_task"] = json.loads((root / "failure.json").read_text())["task"]
    for host in meta["hosts"]:
        directory = root / host
        before = directory / "before"
        end = directory / ("after" if changing else "before")
        row = dict(host=host, status="incomplete", previous="", version="", counts={}, problems=[])
        rows.append(row)
        baseline, final, recovery, phases = {}, {}, {}, {}
        for path in sorted(directory.glob("*/report.json")):
            report = json.loads(path.read_text())
            phases[path.parent.name] = "PASS" if report["ok"] else "FAIL"
            if path.parent == before:
                baseline = report
                row["previous"] = report["device"]["version"] if "device" in report else ""
            if path.parent.name == f"recovered-{host}":
                recovery = report
            if path.parent == end:
                final = report
                row["version"] = report.get("device", {}).get("version", "")
                row["counts"] = report["counts"]
                row["status"] = "passed" if report["ok"] else "failed"
            row["problems"].extend(f"{path.parent.name}: {p}" for p in report["problems"])
            if path.parent != before and (before / "running.cfg").is_file() and (path.parent / "running.cfg").is_file():
                diff = difflib.unified_diff(
                    (before / "running.cfg").read_text().splitlines(True),
                    (path.parent / "running.cfg").read_text().splitlines(True),
                    "before/running.cfg", path.parent.name + "/running.cfg",
                )
                (path.parent / "running.diff").write_text("".join(diff))
        if changing:
            errors = backup_errors(before, baseline) if baseline else []
            row["backups"] = "Missing" if not baseline else "Failed" if errors else "Verified"
            row["problems"].extend(errors)
            if not baseline or not final:
                row["status"] = "incomplete"
            elif row["version"] != meta["target"]:
                row["problems"].append("Final EOS version differs from target")
        if row["problems"] or "FAIL" in phases.values():
            row["status"] = "failed"
        if changing:
            details.extend(switch_details(row, baseline, final, recovery, phases))
    summary = {**meta, "checks": rows}
    if changing:
        summary["markdown"] = write_markdown(root, summary, details).name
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
    parser.add_argument("--verify-backups", action="store_true")
    os.umask(0o077)
    args = parser.parse_args()
    if args.verify_backups:
        verify_backups(args.directory)
    else:
        result = render(args.directory)
        print(args.directory / result.get("markdown", "report.html"))
