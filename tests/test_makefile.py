"""Exercise the operator shortcuts with a stand-in for ansible-playbook."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class MakeShortcuts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        stub = Path(tmp.name) / "ansible-playbook"
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
        stub.chmod(0o700)
        self.env = {
            "PATH": tmp.name + os.pathsep + os.environ["PATH"],
            "HOME": tmp.name,
            "TMPDIR": tmp.name,
        }

    def make(self, *args, cwd=ROOT):
        return subprocess.check_output(
            ["make", "--no-print-directory", *args], cwd=cwd, env=self.env, text=True
        ).splitlines()

    def test_default_is_help_from_either_directory(self):
        menu = self.make("help")
        self.assertEqual(self.make(), menu)
        self.assertEqual(self.make(cwd=ROOT / "ansible"), menu)
        targets = {line.split()[0] for line in menu if line.startswith("  ")}
        self.assertTrue({"facts", "check", "snapshot", "upgrade", "report", "build"} <= targets)

    def test_aliases_select_the_expected_operation(self):
        for alias, operation in (("snapshot", "backup"), ("check", "precheck"), ("verify_mlag", "verify")):
            with self.subTest(alias=alias):
                self.assertEqual(self.make(alias), [
                    "-i", "ansible/inventory.yml", "ansible/playbooks/eos_maintenance.yml",
                    "-e", f"eos_operation={operation}",
                ])

    def test_facts_only_receives_connection_options(self):
        args = self.make("facts", "INVENTORY=lab inventory.yml", "LIMIT=leaf1",
                         "VAULT=lab credentials.yml", "VERSION=4.34.1F", cwd=ROOT / "ansible")
        self.assertEqual(args, [
            "-i", "lab inventory.yml", "--limit", "leaf1", "--ask-vault-pass",
            "-e", "@lab credentials.yml", "ansible/playbooks/eos_facts.yml",
        ])

    def test_maintenance_options(self):
        args = self.make("clean-flash", "LIMIT=leaf1,leaf2", "VERSION=4.34.1F",
                         "DELETE=EOS-4.32.1F.swi", "DELETE_HOST=leaf2")
        self.assertEqual(args, [
            "-i", "ansible/inventory.yml", "--limit", "leaf1,leaf2",
            "ansible/playbooks/eos_maintenance.yml", "-e", "eos_operation=clean-flash",
            "-e", "eos_version=4.34.1F", "-e", "eos_delete_image=EOS-4.32.1F.swi",
            "-e", "eos_delete_host=leaf2",
        ])
