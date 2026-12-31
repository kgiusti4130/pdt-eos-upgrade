"""Run real Ansible orchestration and filesystem tasks against isolated fixtures."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from fixture import manifest


ROOT = Path(__file__).resolve().parents[1]


def exercise(scope, fault="", operation="upgrade"):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        src = ROOT / "ansible"
        for directory in ("roles", "filter_plugins", "playbooks"):
            shutil.copytree(src / directory, base / directory)
        shutil.copy(src / "ansible.cfg", base)
        (base / "action_plugins").mkdir()
        shutil.copy(ROOT / "tests/eos_fixture.py", base / "action_plugins")
        # Mock device access, approvals, image transfers and SSH probes.
        for task in base.rglob("*.yml"):
            text = task.read_text().replace("{{ playbook_dir }}/../../tools/report.py", str(ROOT / "tools/report.py"))
            for module in ("arista.eos.eos_command", "ansible.builtin.pause", "ansible.builtin.wait_for", "ansible.netcommon.net_put"):
                text = text.replace(module + ":", "eos_fixture:")
            if fault == "corrupt_backup" and task.name == "save.yml":
                # Simulate a damaged controller file after copy reported success.
                text += """
- name: Damage a single original backup in the test directory
  ansible.builtin.copy:
    content: "truncated"
    dest: "{{ eos_dir }}/startup.cfg"
    mode: "0600"
  when: eos_phase == 'before' and inventory_hostname == 'leaf3'
"""
            task.write_text(text)
        (base / "inventory.yml").write_text("""
HOME_LAB_EOS:
  vars:
    ansible_connection: local
    eos_rollback_image: EOS-4.31.1F.swi
    eos_recovery_timeout: 1
    eos_poll_interval: 1
  hosts:
    leaf3: {mlag_peer: leaf1, upgrade_order: 2}
    leaf1: {mlag_peer: leaf3, upgrade_order: 1}
    solo: {}
""")
        (base / "releases").mkdir()
        release = manifest()
        if operation == "stage":
            (base / "eos_images").mkdir()
            image = b"test" * 25
            (base / "eos_images" / release["filename"]).write_bytes(image)
            release["sha512"] = hashlib.sha512(image).hexdigest()
        (base / "releases/4.34.1F.yml").write_text(json.dumps(release))
        env = dict(os.environ, ANSIBLE_CONFIG=str(base / "ansible.cfg"), FAULT=fault,
                   SIM_DIR=tmp, ANSIBLE_ACTION_PLUGINS=str(base / "action_plugins"), PYTHONPATH=str(ROOT / "tests"), ANSIBLE_NOCOLOR="1")
        cmd = ["ansible-playbook", "playbooks/eos_maintenance.yml", "--limit", scope,
               "-e", f"eos_operation={operation}", "-e", "eos_version=4.34.1F",
               "-e", f"eos_artifact_directory={tmp}/reports"]
        env["CONFIRM"] = operation
        if operation == "clean-flash":
            env["CONFIRM"] = "EOS-4.32.1F.swi"
            cmd.extend(["-e", "eos_delete_host=leaf3", "-e", "eos_delete_image=" + env["CONFIRM"]])
        run = subprocess.run(cmd, env=env, cwd=base, text=True, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=180)
        try:
            if operation == "upgrade" and scope != "leaf1":
                report = next(base.glob("reports/*/upgrade-????????T??????Z.md"))
                markdown = report.read_text()
                assert str(report) in run.stdout
                assert report.stat().st_mode & 0o777 == 0o600
                assert "router bgp 65000" not in markdown
                assert "EOS upgrade · " + ("FAILED" if fault else "PASSED") in markdown
            if scope == "leaf1":
                assert run.returncode and not (base / "reports").exists()
                assert "reciprocal peer" in run.stdout
            elif fault == "bad_digest":
                assert run.returncode and "Checksum mismatch" in run.stdout
                assert (base / "transferred").exists() and not (base / "solo").exists()
            elif fault == "corrupt_backup":
                assert run.returncode and "Backup verification failed" in run.stdout
                assert "startup.cfg empty or unverified" in markdown
                assert not any((base / name).exists() for name in ("leaf1", "leaf3", "transferred"))
                assert "Require explicit consent" not in run.stdout
            elif fault:
                assert run.returncode and (base / "leaf1").exists() and not (base / "leaf3").exists()
                assert "blue/192.0.2.0/24" in markdown and "Final verification incomplete" in markdown
                result = next(base.glob("reports/*/leaf1/recovered-leaf1/report.json"))
                assert json.loads(result.read_text())["changes"]["routes"]["lost"] == ["blue/192.0.2.0/24"]
            else:
                assert run.returncode == 0
                if operation == "upgrade":
                    assert "4.33.1F | 4.34.1F | Verified | PASSED" in markdown
                    assert "BGP sessions | PASS · 1 | PASS · 1" in markdown
                    assert "OSPFv2 adjacencies | PASS · 1 | PASS · 1" in markdown
                if operation == "stage":
                    assert (base / "transferred").exists()
                if operation == "clean-flash":
                    assert (base / "leaf3.deleted").exists() and not (base / "leaf1.deleted").exists()
                summary = next(base.glob("reports/*/summary.json"))
                assert all(r["status"] == "passed" for r in json.loads(summary.read_text())["checks"])
                assert summary.with_name("report.html").is_file()
                for name in scope.split(","):
                    assert (base / name).exists() == (operation == "upgrade")
                    for phase in (["before", "after"] if operation == "upgrade" else ["before"]):
                        path = next(base.glob(f"reports/*/{name}/{phase}"))
                        report = json.loads((path / "report.json").read_text())
                        assert report["ok"] and report["device"]["serial"] == name
                        assert report["counts"]["ospf"] == report["counts"]["bgp"] == 1
                        for config in ("running.cfg", "startup.cfg", "boot.cfg"):
                            assert (path / config).stat().st_mode & 0o777 == 0o600
                            assert (path / config).read_text().endswith("\n")
            assert not (base / "solo").exists() or scope == "solo"
            print(f"PASS {operation} {scope} fault={fault or 'none'}", flush=True)
        except (AssertionError, StopIteration):
            print(run.stdout[-5200:])
            raise


if __name__ == "__main__":
    exercise("leaf1")
    exercise("solo", operation="plan")
    exercise("solo", operation="stage")
    exercise("solo", operation="stage", fault="bad_digest")
    exercise("leaf3,leaf1", operation="clean-flash")
    exercise("solo")
    exercise("leaf3,leaf1", fault="corrupt_backup")
    exercise("leaf3,leaf1", fault="leaf1")
    exercise("leaf3,leaf1")
