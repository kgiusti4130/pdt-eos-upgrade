"""Tests run with the Python standard library, no Ansible or devices required."""
import sys
from pathlib import Path
import unittest

from fixture import responses, manifest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ansible/filter_plugins"))
import eos  # noqa: E402


def snapshot(raw, before=None, paired=True, reboot=False):
    queries = eos.commands(raw["show running-config"], paired, False)
    stdout = [raw[c["command"] if isinstance(c, dict) else c] for c in queries.values()]
    return eos.analyze(stdout, queries, before or {}, "4.34.1F" if reboot else "", reboot, {})


class SnapshotChecks(unittest.TestCase):
    def setUp(self):
        self.before = snapshot(responses())
        self.assertTrue(self.before["ok"], self.before["problems"])

    def test_no_protocol_commands_on_l2_switch(self):
        queries = eos.commands("hostname l2", False, False, False)
        self.assertFalse({"ospf", "bgp", "routes6", "sanity", "power"} & queries.keys())
        self.assertIn("routes", queries)

    def test_reboot_ignores_time_and_counters(self):
        raw = responses(upgraded=True)
        raw["show interfaces status"]["interfaceStatuses"]["Ethernet1"]["lastChange"] = 234
        raw["show bgp summary vrf all"]["vrfs"]["blue"]["peers"]["10.0.0.2"]["inMsgQueue"] = 52
        self.assertTrue(snapshot(raw, self.before, reboot=True)["ok"])

    def test_changes_block_continuation(self):
        mutations = {
            "interfaces": ("show interfaces status", ["interfaceStatuses", "Ethernet1", "linkStatus"], "notconnect"),
            "port_channels": ("show port-channel", ["portChannels", "Port-Channel1", "activePorts"], {}),
            "routes": ("show ip route vrf all", ["vrfs", "blue", "routes", "192.0.2.0/24", "vias"], []),
            "ospf": ("show ip ospf neighbor vrf all", ["vrfs", "default", "instList", "1", "ospfNeighborEntries"], []),
            "bgp": ("show bgp summary vrf all", ["vrfs", "blue", "peers", "10.0.0.2", "peerState"], "Idle"),
            "environment": ("show system environment power", ["powerSupplies", "1", "state"], "failed"),
        }
        for group, (command, fields, value) in mutations.items():
            with self.subTest(group=group):
                raw = responses()
                mapping = raw[command]
                for field in fields[:-1]:
                    mapping = mapping[field]
                mapping[fields[-1]] = value
                result = snapshot(raw, self.before)
                self.assertFalse(result["ok"])
                self.assertTrue(any(result["changes"][group].values()))

    def test_equal_count_route_replacement(self):
        raw = responses()
        routes = raw["show ip route vrf all"]["vrfs"]["blue"]["routes"]
        routes["203.0.113.0/24"] = routes.pop("192.0.2.0/24")
        report = snapshot(raw, self.before)
        self.assertFalse(report["ok"])
        self.assertEqual(report["changes"]["routes"]["lost"], ["blue/192.0.2.0/24"])
        self.assertEqual(report["changes"]["routes"]["added"], ["blue/203.0.113.0/24"])

    def test_mlag_safety(self):
        for update in ({"state": "disabled"}, {"peerLinkStatus": "down"}, {"localIntfStatus": "down"},
                       {"portsErrdisabled": True}, {"negStatus": "disconnected"}, {"reloadDelay": 800},
                       {"mlagPorts": {"Active-partial": 1, "Inactive": 0, "Active-full": 1}}):
            raw = responses()
            raw["show mlag detail"].update(update)
            self.assertFalse(snapshot(raw)["ok"], update)
        raw = responses()
        raw["show mlag issu warnings"] = "STP is not restartable."
        self.assertFalse(snapshot(raw)["ok"])
        raw = responses()
        raw["show mlag config-sanity"]["interfaceConfiguration"] = {"Po1": "mismatch"}
        self.assertFalse(snapshot(raw)["ok"])

    def test_unmapped_mlag_is_not_standalone(self):
        self.assertFalse(snapshot(responses(), paired=False)["ok"])
        self.assertTrue(snapshot(responses(paired=False), paired=False)["ok"])

    def test_unknown_schema_is_not_an_empty_routing_table(self):
        raw = responses()
        raw["show ip route vrf all"] = {}
        self.assertFalse(snapshot(raw, self.before)["ok"])

    def test_reboot_must_use_target(self):
        self.assertFalse(snapshot(responses(), self.before, reboot=True)["ok"])
        raw = responses(upgraded=True)
        raw["more flash:boot-config"] = "SWI=flash:/EOS-4.33.1F.swi"
        self.assertFalse(snapshot(raw, self.before, reboot=True)["ok"])

    def test_config_drift_and_unsaved_changes(self):
        raw = responses()
        raw["show running-config"] += "\ninterface Ethernet10"
        self.assertFalse(snapshot(raw)["ok"])
        raw["show startup-config"] += "\ninterface Ethernet10"
        self.assertFalse(snapshot(raw, self.before)["ok"])


class ImageChecks(unittest.TestCase):
    def setUp(self):
        self.before = snapshot(responses())
        self.release = manifest()

    def plan(self, op="upgrade"):
        return eos.image_plan(self.before, self.release, self.release["version"], op, 240)

    def test_capacity_accounts_for_staging_and_boot(self):
        self.before["flash"]["free"] = 240 * 1024**2 + 100
        self.assertFalse(self.plan()["transfer"])
        del self.before["flash"]["files"][self.release["filename"]]
        with self.assertRaises(ValueError):
            self.plan()
        self.before["flash"]["free"] += 100
        self.assertTrue(self.plan()["transfer"])

    def test_unsupported_model_and_direction(self):
        with self.assertRaises(ValueError):
            self.plan("downgrade")
        self.release["models"]["TEST"]["mlag_compatible_from"] = []
        with self.assertRaises(ValueError):
            self.plan()
        self.release["models"] = {}
        with self.assertRaises(ValueError):
            self.plan()

    def test_downgrade(self):
        self.release.update(version="4.32.1F", filename="EOS-4.32.1F.swi")
        self.assertFalse(self.plan("downgrade")["transfer"])

    def test_model_scoped_checksum(self):
        self.release["models"]["OTHER"] = {"optimized_md5": "a" * 32}
        self.assertFalse(eos.digest_ok("a" * 32, self.plan()["digests"]))
        self.assertTrue(eos.digest_ok("verify /md5 (image) = " + "b" * 32, self.plan()["digests"]))
        self.assertFalse(eos.digest_ok("b" * 33, self.plan()["digests"]))

    def test_protected_images(self):
        self.before["flash"]["files"].update({"EOS-4.30.1F.swi": 12, "EOS-doc.swi": 20})
        self.assertFalse(eos.cleanup_candidates(self.before, "", "4.34.1F"))
        self.assertEqual(eos.cleanup_candidates(self.before, "EOS-4.32.1F.swi", "4.34.1F"),
                         {"EOS-4.30.1F.swi": 12, "EOS-4.31.1F.swi": 100})

    def test_cleanup_rejects_changed_boot_path(self):
        raw = responses()
        check = [raw[key] for key in ("dir flash:", "more flash:boot-config", "show version")]
        args = (self.before, "EOS-4.31.1F.swi", "4.34.1F", "EOS-4.32.1F.swi")
        self.assertTrue(eos.delete_safe(check, *args))
        check[1] = "SWI=flash:/EOS-4.32.1F.swi"
        self.assertFalse(eos.delete_safe(check, *args))

    def test_ambiguous_or_missing_flash_data(self):
        with self.assertRaises(ValueError):
            eos.flash_listing("Memory free: 1234")
        with self.assertRaises(ValueError):
            eos.boot_file("SWI=flash:/one.swi\nSWI=flash:/two.swi")
