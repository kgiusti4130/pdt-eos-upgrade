"""Offline action plugin installed only in a temporary copy by integration.py."""

import os
from pathlib import Path

from ansible.plugins.action import ActionBase
from fixture import responses


class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        args = self._task.args
        transferred = Path(os.environ["SIM_DIR"]) / "transferred"
        if "src" in args:
            assert os.environ["CONFIRM"] == "stage" and not transferred.exists()
            assert args["dest"] == "/mnt/flash/EOS-4.34.1F.swi"
            assert args["protocol"] == "scp" and args["mode"] == "binary"
            transferred.write_bytes(Path(args["src"]).read_bytes())
            return {"changed": True}
        if "prompt" in args:
            return {"user_input": os.environ["CONFIRM"]}
        if "commands" not in args:
            assert args["state"] in ("stopped", "started")
            return {"changed": False}
        host = self._task.delegate_to or task_vars["inventory_hostname"]
        marker = Path(os.environ["SIM_DIR"]) / host
        data = responses(host, marker.exists(), host != "solo")
        if os.environ["CONFIRM"] == "stage" and not transferred.exists():
            data["dir flash:"] = "\n".join(line for line in data["dir flash:"].splitlines() if "EOS-4.34.1F" not in line)
        deleted = marker.with_suffix(".deleted")
        if deleted.exists():
            data["dir flash:"] = "\n".join(line for line in data["dir flash:"].splitlines() if "EOS-4.32.1F" not in line)
        if os.environ.get("FAULT") == host and marker.exists():
            data["show ip route vrf all"]["vrfs"]["blue"]["routes"].clear()
        stdout = []
        for query in args["commands"]:
            command = query["command"] if isinstance(query, dict) else query
            if command.startswith("install source"):
                assert not marker.exists()
                assert host != "leaf3" or marker.with_name("leaf1").exists()
                marker.write_text(command)
                stdout.append("Reloading")
            elif command.startswith("delete flash:"):
                assert host == "leaf3" and command == "delete flash:EOS-4.32.1F.swi"
                deleted.write_text(command)
                stdout.append("Deleted")
            elif command.startswith("verify /md5"):
                stdout.append("verify /md5 = " + ("c" if os.environ["FAULT"] == "bad_digest" else "b") * 32)
            else:
                stdout.append(data[command])
        return {"stdout": stdout, "stdout_lines": [], "changed": False}
