"""Normalize EOS snapshots and make fail-closed maintenance decisions."""

import hashlib
import re


VERSION = r"[0-9]+(?:\.[0-9]+){2,3}[MF]"
IMAGE = rf"EOS(?:64)?-({VERSION})\.swi"


def flash_listing(text):
    free = re.search(r"([\d,]+)\s+bytes free", text)
    if not free:
        raise ValueError("Cannot determine flash free bytes")
    files = {}
    for line in text.splitlines():
        match = re.match(r"^\s*(?:\d+\s+)?-[rwx-]+\s+([\d,]+)\s+.+\s+([\w.-]+\.swi)\s*$", line)
        if match:
            files[match[2]] = int(match[1].replace(",", ""))
    return {"free": int(free[1].replace(",", "")), "files": files}


def boot_file(text):
    matches = re.findall(r"(?im)^\s*(?:SWI\s*=|Software image:)\s*(?:flash:/?|/mnt/flash/)([\w.-]+\.swi)\s*$", text)
    if len(matches) != 1:
        raise ValueError("Expected exactly one local flash image in boot-config")
    return matches[0]


def version_key(value):
    if not re.fullmatch(VERSION, value):
        raise ValueError("Unsupported EOS release format")
    numbers = list(map(int, value[:-1].split(".")))
    return numbers + [0] * (4 - len(numbers))


def image_plan(before, release, target, operation, reserve_mb):
    current = before["device"]["version"]
    model = before["device"]["model"]
    direction = version_key(target) > version_key(current)
    if version_key(current) == version_key(target) or (
        operation in ("upgrade", "downgrade") and direction != (operation == "upgrade")
    ):
        raise ValueError("Wrong upgrade/downgrade direction or ambiguous version")
    filename = release["filename"]
    match = re.fullmatch(IMAGE, filename)
    if not match or match[1] != target or release["version"] != target:
        raise ValueError("Target and approved manifest filename/version disagree")
    approval = release["models"].get(model)
    if not approval or not isinstance(approval["from_versions"], list) or current not in approval["from_versions"]:
        raise ValueError(f"Unapproved release path for {model} from {current}")
    compatible = approval.get("mlag_compatible_from", [])
    if before["mlag"] and (not isinstance(compatible, list) or current not in compatible):
        raise ValueError(f"MLAG interoperability not approved for {current} to {target}")
    digests = [release["md5"]]
    if "optimized_md5" in approval:
        digests.append(approval["optimized_md5"])
    if not all(re.fullmatch("[0-9a-f]{32}", digest) for digest in digests):
        raise ValueError("Invalid MD5 in manifest")
    if not re.fullmatch("[0-9a-f]{128}", release["sha512"]):
        raise ValueError("Invalid SHA-512 in manifest")
    size = release["size_bytes"]
    if not isinstance(size, int) or size <= 0 or int(reserve_mb) < 0:
        raise ValueError("Invalid size or reserve")
    files = before["flash"]["files"]
    boot = before["boot"]
    if boot not in files or not files[boot] or boot == filename or not re.fullmatch(rf"EOS(?:64)?-{re.escape(current)}\.swi", boot):
        raise ValueError("Cannot confirm a distinct, versioned local recovery image")
    transfer = filename not in files
    reserve = size + int(reserve_mb) * 1024**2
    required = reserve + (size if transfer else 0)
    if before["flash"]["free"] < required:
        raise ValueError(f"Insufficient flash: require {required} free bytes")
    return dict(filename=filename, transfer=transfer, digests=digests, boot_bytes=reserve)


def digest_ok(output, allowed):
    matches = re.findall(r"(?i)(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])", output)
    return len(matches) == 1 and matches[0].lower() in allowed


def boot_space(text, image):
    flash = flash_listing(text)
    return bool(flash["files"].get(image["filename"])) and flash["free"] >= image["boot_bytes"]


def cleanup_candidates(before, rollback, target):
    files = before["flash"]["files"]
    current = before["device"]["version"]
    boot = before["boot"]
    if not files.get(boot) or not files.get(rollback) or rollback == boot or not target:
        return {}
    return {
        filename: size
        for filename, size in files.items()
        if (match := re.fullmatch(IMAGE, filename))
        and filename not in (boot, rollback)
        and match[1] not in (current, target)
        and version_key(match[1]) < version_key(current)
    }



def delete_safe(stdout, before, rollback, target, filename):
    directory, boot, device = stdout
    return (
        device["serialNumber"] == before["device"]["serial"]
        and device["version"] == before["device"]["version"]
        and boot_file(boot) == before["boot"]
        and flash_listing(directory)["files"] == before["flash"]["files"]
        and filename in cleanup_candidates(before, rollback, target)
    )


def commands(config, paired, ipv6, environment=True):
    """Keep the same query set after reload, even if a protocol disappears."""
    queries = {
        "running": "show running-config",
        "startup": "show startup-config",
        "boot": "more flash:boot-config",
        "blocked_ports": "show spanning-tree blockedports",
        "ip_interfaces": "show ip interface brief",
        "directory": "dir flash:",
    }
    show = {
        "version": "show version",
        "mlag": "show mlag detail",
        "interfaces": "show interfaces status",
        "channels": "show port-channel",
        "routes": "show ip route vrf all",
    }
    if environment:
        for name in ("temperature", "cooling", "power"):
            show[name] = "show system environment " + name
    if paired:
        queries["mlag_interfaces"] = "show mlag interfaces"
        show["sanity"] = "show mlag config-sanity"
        queries["issu"] = "show mlag issu warnings"
    if re.search(r"(?m)^router bgp\s+", config):
        show["bgp"] = "show bgp summary vrf all"
    if re.search(r"(?m)^router ospf(?:\s|$)", config):
        show["ospf"] = "show ip ospf neighbor vrf all"
    if ipv6:
        show["routes6"] = "show ipv6 route vrf all"
    for key, command in show.items():
        queries[key] = {"command": command, "output": "json"}
    return queries


def config_hash(text):
    # EOS adds command, device and timestamp comments to displayed configs.
    lines = [s.rstrip() for s in text.splitlines() if s.strip() and not s.startswith("!") and s.strip() != "end"]
    if not lines:
        raise ValueError("No configuration returned")
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def operational_metrics(raw):
    """Stable identities and forwarding state only, never timestamps or counters."""
    statuses = raw["interfaces"]["interfaceStatuses"]
    interfaces = {name: row["linkStatus"] for name, row in statuses.items()}
    if not interfaces:
        raise ValueError("Missing interface status")
    channels = {}
    for name, row in raw["channels"]["portChannels"].items():
        channels[name] = {
            "active": sorted(row["activePorts"]),
            "inactive": sorted(row["inactivePorts"]),
            "status": row.get("linkStatus", interfaces.get(name, "up" if row["activePorts"] else "down")),
        }
    result = {"interfaces": interfaces, "port_channels": channels}
    if "power" in raw:
        result["environment"] = {
            "temperature": raw["temperature"]["systemStatus"],
            "cooling": raw["cooling"]["systemStatus"],
            "power": {slot: psu["state"] for slot, psu in raw["power"]["powerSupplies"].items()},
        }
    for family in ("routes", "routes6"):
        if family not in raw:
            continue
        routes = result[family] = {}
        for vrf, table in raw[family]["vrfs"].items():
            for prefix, route in table["routes"].items():
                paths = sorted((f"{via.get('nexthopAddr', '')}@{via.get('interface', '')}"
                                for via in route.get("vias", [])))
                routes[f"{vrf}/{prefix}"] = {
                    "protocol": route["routeType"], "action": route.get("routeAction"), "paths": paths,
                }
    if "bgp" in raw:
        bgp = result["bgp"] = {}
        for vrf, data in raw["bgp"]["vrfs"].items():
            for address, peer in data["peers"].items():
                bgp[f"{vrf}/{address}"] = {
                    "state": peer["peerState"],
                    "families": {k: v["afiSafiState"] for k, v in peer.items()
                                 if isinstance(v, dict) and "afiSafiState" in v},
                }
    if "ospf" in raw:
        ospf = result["ospf"] = {}
        for vrf, data in raw["ospf"]["vrfs"].items():
            for process, instance in data["instList"].items():
                for row in instance["ospfNeighborEntries"]:
                    interface = row.get("interfaceName") or row.get("interface") or row.get("interfaceAddress", "")
                    key = f"{vrf}/{process}/{row['routerId']}/{interface}"
                    ospf.setdefault(key, []).append(row["adjacencyState"])
        for states in ospf.values():
            states.sort()
    return result


def check_mlag(raw, problems):
    state = raw["mlag"]
    if "sanity" not in raw:
        if state["state"] != "disabled":
            problems.append("MLAG not disabled on declared standalone. Include and map both peers")
        return {}
    for key, want in (("state", "active"), ("negStatus", "connected"), ("peerLinkStatus", "up"),
                      ("localIntfStatus", "up"), ("portsErrdisabled", False)):
        if state.get(key) != want:
            problems.append(f"MLAG {key} expected {want}, observed {state.get(key)}")
    for key in ("Active-partial", "Inactive"):
        if state.get("mlagPorts", {}).get(key) != 0:
            problems.append(f"MLAG {key} missing or nonzero")
    sanity = raw["sanity"]
    if not sanity.get("mlagActive") or sanity["globalConfiguration"] or sanity["interfaceConfiguration"]:
        problems.append("MLAG configuration inconsistent or inactive")
    # The compatibility reminder is informational. Approval is checked in the manifest.
    warnings = " ".join(raw["issu"].split())
    warnings = re.sub(r"Please use the MLAG ISSU Compatibility Check tool at \S+ to verify ISSU compatibility\.", "", warnings, flags=re.I)
    warnings = re.sub(r"If you are performing an upgrade, and the Release Notes for the new version of EOS indicate that "
                      r"MLAG is not backwards-compatible with the currently installed version \([^)]+\), the upgrade will result in packet loss\.",
                      "", warnings, flags=re.I)
    if warnings.strip().lower().rstrip(".") not in ("", "no warnings", "no mlag issu warnings"):
        problems.append(f"Unresolved MLAG ISSU warnings: {warnings.strip()}")
    delay = max(state["reloadDelay"], state["reloadDelayNonMlag"])
    if raw["version"]["uptime"] < delay:
        problems.append(f"Waiting for MLAG reload delay ({delay}s)")
    identity = {key: state[key] for key in ("domainId", "systemId", "peerAddress")}
    if not all(identity.values()) or identity["systemId"] == "00:00:00:00:00:00":
        problems.append("Incomplete MLAG identity")
    identity["active_full"] = state["mlagPorts"]["Active-full"]
    return identity


def compare(before, after):
    changes = {}
    for name in before.keys() | after.keys():
        left, right = before.get(name, {}), after.get(name, {})
        changes[name] = {
            "lost": sorted(left.keys() - right.keys()),
            "added": sorted(right.keys() - left.keys()),
            "changed": {k: {"before": left[k], "after": right[k]}
                        for k in sorted(left.keys() & right.keys()) if left[k] != right[k]},
        }
    return changes


def analyze(stdout, queries, prior, version, rebooted, staged):
    problems = []
    checks = {}
    report = {"ok": False, "problems": problems, "counts": {}, "changes": {}, "checks": checks}

    def fail(key, message):
        checks[key] = False
        problems.append(message)

    try:
        raw = dict(zip(queries, stdout, strict=True))
        if not prior:
            # save.yml writes the verbatim command response followed by one LF.
            report["backup_sha256"] = {
                name: hashlib.sha256((raw[name] + "\n").encode()).hexdigest()
                for name in ("running", "startup", "boot")
            }
        info = raw["version"]
        device = {"version": info["version"], "model": info["modelName"], "serial": info["serialNumber"],
                  "boot_time": info.get("bootupTimestamp")}
        checks["device"] = True
        if not all(device[k] for k in ("version", "model", "serial")):
            fail("device", "Incomplete switch identity")
        report["device"] = device
        report["boot"] = boot_file(raw["boot"])
        checks["boot"] = True
        report["flash"] = flash_listing(raw["directory"])
        report["running_hash"] = config_hash(raw["running"])
        checks["configuration"] = True
        if report["running_hash"] != config_hash(raw["startup"]):
            fail("configuration", "Running/startup configuration mismatch. Resolve unsaved changes")
        if version and device["version"] != version:
            fail("device", f"Expected EOS {version}, observed {device['version']}")
        if staged and not rebooted:
            checks["boot_space"] = boot_space(raw["directory"], staged)
            if not checks["boot_space"]:
                fail("boot_space", "Staged SWI or boot space missing")
        previous_errors = len(problems)
        report["mlag"] = check_mlag(raw, problems)
        checks["mlag"] = len(problems) == previous_errors
        metrics = report["metrics"] = operational_metrics(raw)
        report["counts"] = {k: len(v) for k, v in metrics.items()}
        checks.update(dict.fromkeys(metrics, True))
        if "environment" in metrics:
            env = metrics["environment"]
            if env["temperature"] != "temperatureOk" or env["cooling"] != "coolingOk":
                fail("environment", "Temperature or cooling alarm")
            if not env["power"] or any(state != "ok" for state in env["power"].values()):
                fail("environment", "Missing or unhealthy power supply")
        for name, state in metrics["interfaces"].items():
            if state.lower().replace("-", "") == "errdisabled":
                fail("interfaces", f"{name} is errdisabled")
        for key, peer in metrics.get("bgp", {}).items():
            if peer["state"].lower() != "established":
                fail("bgp", f"BGP {key} {peer['state']}")
        for key, states in metrics.get("ospf", {}).items():
            if any(s.lower() not in ("full", "2way", "two-way", "2-way") for s in states):
                fail("ospf", f"OSPF {key} {states}")
        if prior:
            if prior["mlag"] != report["mlag"]:
                fail("mlag", "MLAG identity or active-full count changed")
            if any(prior["device"][k] != device[k] for k in ("serial", "model")):
                fail("device", "Device identity changed")
            if rebooted:
                if device["boot_time"] is not None and device["boot_time"] == prior["device"]["boot_time"]:
                    fail("device", "Boot timestamp unchanged")
                if not re.fullmatch(rf"EOS(?:64)?-{re.escape(version)}\.swi", report["boot"]):
                    fail("boot", "Boot configuration does not point to the requested release")
            elif prior["boot"] != report["boot"]:
                fail("boot", "Boot image changed before maintenance")
            if prior["running_hash"] != report["running_hash"]:
                fail("configuration", "Running configuration changed. Compare saved running.cfg files")
            changes = report["changes"] = compare(prior["metrics"], metrics)
            for name, delta in changes.items():
                for kind, entries in delta.items():
                    if entries:
                        fail(name, f"{name} {kind} ({len(entries)}): {', '.join(list(entries)[:4])}")
        report["ok"] = not problems
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        problems.append(f"Missing or invalid EOS response: {exc}")
    return report


class FilterModule:
    def filters(self):
        return {
            "eos_image_plan": image_plan,
            "eos_digest_ok": digest_ok,
            "eos_boot_space": boot_space,
            "eos_flash": flash_listing,
            "eos_delete_safe": delete_safe,
            "eos_cleanup_candidates": cleanup_candidates,
            "eos_commands": commands,
            "eos_analyze": analyze,
        }
