"""Synthetic switch responses. No transport or real inventory is used."""


def responses(host="leaf1", upgraded=False, paired=True):
    version = "4.34.1F" if upgraded else "4.33.1F"
    config = "hostname " + host + "\nrouter ospf 1\nrouter bgp 65000\nend"
    pair = dict(
        state="active", negStatus="connected", localIntfStatus="up", peerLinkStatus="up",
        portsErrdisabled=False, domainId="fabric", systemId="02:00:00:00:00:01",
        peerAddress="10.0.0.2" if host == "leaf1" else "10.0.0.1",
        reloadDelay=300, reloadDelayNonMlag=330,
        mlagPorts={"Active-full": 1, "Active-partial": 0, "Inactive": 0},
    )
    return {
        "show version": dict(version=version, modelName="TEST", serialNumber=host, uptime=500,
                             bootupTimestamp=200 if upgraded else 100),
        "show running-config": "! Command: show running-config\n" + config,
        "show startup-config": config,
        "show spanning-tree blockedports": "None",
        "show ip interface brief": "Ethernet1 up",
        "show mlag interfaces": "Po1 active-full",
        "show system environment temperature": {"systemStatus": "temperatureOk"},
        "show system environment cooling": {"systemStatus": "coolingOk"},
        "show system environment power": {"powerSupplies": {"1": {"state": "ok"}}},
        "more flash:boot-config": "SWI=flash:/EOS-" + version + ".swi",
        "dir flash:": "\n".join([
            "-rwx 100 May 4 12:34 EOS-4.31.1F.swi",
            "-rwx 100 May 4 12:34 EOS-4.32.1F.swi",
            "-rwx 100 May 4 12:34 EOS-4.33.1F.swi",
            "-rwx 100 May 4 12:34 EOS-4.34.1F.swi",
            "1000000000 bytes total (500000000 bytes free)",
        ]),
        "show mlag detail": pair if paired else {"state": "disabled"},
        "show mlag config-sanity": dict(mlagActive=True, globalConfiguration={}, interfaceConfiguration={}),
        "show mlag issu warnings": "",
        "show interfaces status": {"interfaceStatuses": {"Ethernet1": {"linkStatus": "connected"}}},
        "show port-channel": {"portChannels": {"Port-Channel1": {"activePorts": {"Ethernet1": {}}, "inactivePorts": {}}}},
        "show ip route vrf all": {"vrfs": {"blue": {"routes": {
            "192.0.2.0/24": {"routeType": "bgp", "vias": [{"nexthopAddr": "10.0.0.2", "interface": "Ethernet1"}]},
        }}}},
        "show bgp summary vrf all": {"vrfs": {"blue": {"peers": {"10.0.0.2": {"peerState": "Established"}}}}},
        "show ip ospf neighbor vrf all": {"vrfs": {"default": {"instList": {"1": {"ospfNeighborEntries": [
            {"routerId": "10.0.0.2", "adjacencyState": "full", "interfaceName": "Ethernet1"},
        ]}}}}},
    }


def manifest():
    return {
        "version": "4.34.1F", "filename": "EOS-4.34.1F.swi", "size_bytes": 100,
        "sha512": "a" * 128, "md5": "b" * 32,
        "models": {"TEST": {"from_versions": ["4.33.1F"], "mlag_compatible_from": ["4.33.1F"]}},
    }
