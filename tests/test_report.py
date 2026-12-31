"""Check the generated Markdown using synthetic EOS snapshots."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from fixture import responses
from test_eos import snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import report  # noqa: E402


def save_snapshot(root, host, phase, raw, prior=None):
    directory = root / host / phase
    directory.mkdir(parents=True, exist_ok=True)
    result = snapshot(raw, prior, reboot=bool(prior))
    for name, command in (("running", "show running-config"), ("startup", "show startup-config"),
                          ("boot", "more flash:boot-config")):
        config = directory / f"{name}.cfg"
        config.write_bytes((raw[command] + "\n").encode())
        config.chmod(0o600)
    (directory / "report.json").write_text(json.dumps(result))
    return result


class ReportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "20261231T093055Z-test"
        self.root.mkdir()
        self.meta = {"operation": "upgrade", "target": "4.34.1F", "hosts": ["leaf1"]}
        (self.root / "run.json").write_text(json.dumps(self.meta))
        self.before = save_snapshot(self.root, "leaf1", "before", responses())

    def render(self):
        summary = report.render(self.root)
        path = self.root / summary["markdown"]
        self.assertEqual(path.name, "upgrade-20261231T093055Z.md")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        text = path.read_text()
        self.assertNotIn("router bgp 65000", text)
        self.assertNotIn(self.before["running_hash"], text)
        return text

    def test_missing_snapshot_and_regeneration(self):
        self.assertIn("EOS upgrade · INCOMPLETE", self.render())
        save_snapshot(self.root, "leaf1", "after", responses(upgraded=True), self.before)
        text = self.render()
        self.assertIn("EOS upgrade · PASSED", text)
        self.assertIn("2026-12-31 09:30:55 UTC", text)
        self.assertIn("4.33.1F | 4.34.1F | Verified | PASSED", text)
        self.assertIn("Interface status | PASS · 1 | PASS · 1", text)
        self.assertIn("Port channels and members | PASS · 1 | PASS · 1", text)
        self.assertNotIn("IPv6 routes", text)
        self.assertEqual(len(list(self.root.glob("*.md"))), 1)

    def test_equal_route_counts_can_fail(self):
        raw = responses(upgraded=True)
        routes = raw["show ip route vrf all"]["vrfs"]["blue"]["routes"]
        routes["203.0.113.0/24"] = routes.pop("192.0.2.0/24")
        save_snapshot(self.root, "leaf1", "after", raw, self.before)
        text = self.render()
        self.assertIn("EOS upgrade · FAILED", text)
        self.assertIn("IPv4 routes and next hops | PASS · 1 | **FAIL** · 1", text)
        self.assertIn("blue/192.0.2.0/24", text)
        self.assertIn("blue/203.0.113.0/24", text)

    def test_failed_recovery_separate_from_final_checks(self):
        raw = responses(upgraded=True)
        raw["show bgp summary vrf all"]["vrfs"]["blue"]["peers"]["10.0.0.2"]["peerState"] = "Idle"
        save_snapshot(self.root, "leaf1", "recovered-leaf1", raw, self.before)
        text = self.render()
        self.assertIn("| Before | Recovery |", text)
        self.assertIn("BGP sessions | PASS · 1 | **FAIL** · 1", text)
        self.assertIn("Final verification incomplete", text)
        self.assertIn("leaf1/recovered-leaf1/report.json", text)

    def test_controller_backup_verification(self):
        report.verify_backups(self.root)
        for name in ("running", "startup", "boot"):
            path = self.root / "leaf1" / "before" / f"{name}.cfg"
            original = path.read_bytes()
            path.chmod(0o644)
            with self.assertRaisesRegex(SystemExit, "0600"):
                report.verify_backups(self.root)
            path.chmod(0o600)
            path.write_bytes(b"truncated")
            with self.assertRaisesRegex(SystemExit, "unverified"):
                report.verify_backups(self.root)
            path.unlink()
            with self.assertRaisesRegex(SystemExit, "missing"):
                report.verify_backups(self.root)
            path.write_bytes(original)
            path.chmod(0o600)

    def test_other_operations_keep_original_formats(self):
        self.meta["operation"] = "plan"
        (self.root / "run.json").write_text(json.dumps(self.meta))
        result = report.render(self.root)
        self.assertNotIn("markdown", result)
        self.assertTrue((self.root / "summary.json").is_file())
        self.assertTrue((self.root / "report.html").is_file())
