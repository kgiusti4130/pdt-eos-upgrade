# Arista EOS maintenance

Use one Ansible workflow to inspect, back up, stage, upgrade and downgrade standalone EOS switches or complete MLAG pairs. It compares the forwarding state of each switch with its own baseline before allowing the next reload.

**Start with `make help` and `make test`.** These commands do not contact switches. All operational commands, including `plan`, use the selected inventory. The checked-in lab addresses are real inventory entries. No credentials, approved release, firmware or assumed MLAG relationships are supplied.

## Quick start

From the repository root, open the VS Code development container or use Docker Compose.

```sh
make build
docker compose -f .devcontainer/docker-compose.yml run --rm eos-upgrade bash
make help
make test
make integration
```

The development image includes Ansible, Git and validation tools. The smaller runtime image uses the same Python constraints and collection pins.

```sh
docker build --target runtime -t eos-maintenance .devcontainer
docker run --rm -it -v "$PWD:/workspace" eos-maintenance make help
```

The container runs as `eosuser`. Give it write access to the artifact directory and direct IP connectivity to each switch. The SSH-down/up checks originate from this controller. Verify connectivity through any VPN and verify the switch SSH host keys independently before provisioning `~/.ssh/known_hosts` inside the container. For example, add a read-only volume for a dedicated verified known_hosts file at `/home/eosuser/.ssh/known_hosts`. SSH credentials and agent sockets are not mounted automatically.

### Prerequisites and scope

- Use a maintenance window, console access and a separately tested recovery image. A standalone reload interrupts traffic. Single-attached MLAG endpoints can lose service during peer maintenance.
- Validate the exact hardware, commands, EOS release path and mixed-version compatibility in a lab. This workflow targets fixed-configuration, single-supervisor EOS devices with a versioned local flash image. Dual supervisors, hitless upgrades, automatic rollback and automatic software downloads are outside its scope.
- Provide authorized SSH access with enable privilege, reads of running/startup/boot configuration, SCP write access for staging and permission for the intended install or deletion. Use the site's approved AAA policy.
- Check the [Arista upgrade procedure](https://www.arista.com/en/um-eos/eos-standard-upgrades-and-downgrades), [MLAG upgrade guidance](https://www.arista.com/en/um-eos/eos-multi-chassis-link-aggregation) and release notes before approving a release.
- Use one maintenance session per fabric. Serialization is scoped to a single Ansible invocation.

## Configure inventory and access

Copy [the inventory](ansible/inventory.yml) to `ansible/inventory.local.yml` and edit your private copy. Keep it under `ansible/` to inherit [EOS connection settings](ansible/group_vars/HOME_LAB_EOS.yml). An external inventory must supply the same group variables. Use `HOME_LAB_EOS` as the parent group, including for an alternate inventory.

```yaml
---
HOME_LAB_EOS:
  children:
    standalone:
      hosts:
        edge01:
          ansible_host: 192.0.2.10
    leaf_pair_01:
      hosts:
        leaf01:
          ansible_host: 192.0.2.11
          mlag_peer: leaf02
          upgrade_order: 1
        leaf02:
          ansible_host: 192.0.2.12
          mlag_peer: leaf01
          upgrade_order: 2
```

Use reciprocal inventory names and exactly one member of each order. Both must be in the limit. The play checks the live domain, shared system ID, distinct peer addresses and serial numbers. Omit both fields on standalone devices. Unexpected active, disabled or unhealthy MLAG blocks a change.

Use SSH keys or create an encrypted variables file inside the container. Set `ansible_user`, `ansible_password` if needed and `ansible_become_password` if enable requires it. Never put plaintext passwords in the inventory or Make arguments.

```sh
ansible-vault create ansible/access.vault.yml
export VAULT=ansible/access.vault.yml
export INVENTORY=ansible/inventory.local.yml
ansible-inventory -i "$INVENTORY" --graph
make plan LIMIT=leaf_pair_01
```

With `VAULT` set, Make prompts for its password each time. Unset it when using other authentication. Rotate any credentials previously committed to this repository if they were ever in use.

## Make shortcuts

Run `make` or `make help` from the repository root or `ansible/` to see the grouped command menu. Use `make build` on the Docker host. Run the playbook shortcuts inside the development container with the inventory and credentials configured above.

```sh
make facts LIMIT=leaf01
make snapshot LIMIT=leaf_pair_01
make check LIMIT=leaf_pair_01
```

The [facts playbook](ansible/playbooks/eos_facts.yml) reads basic device information without creating backups or requiring both MLAG peers. For verbose Ansible troubleshooting, use `ANSIBLE_VERBOSITY=3 make facts LIMIT=leaf01`. The other shortcuts use the maintenance workflow and require both members of each MLAG pair.

## Prepare an approved release

1. Obtain the original SWI from Arista and verify its authenticity against a trusted source. Keep the currently running release for recovery. The configuration backups do not contain firmware.
2. Create `ansible/eos_images/` and place the image there. Use a filename such as `EOS-<version>.swi` or `EOS64-<version>.swi`.
3. Copy [example.yml](ansible/releases/example.yml) to `ansible/releases/<version>.yml`. Replace every placeholder. Keep one image variant per run. Use separate selections and manifests for different variants.
4. Set the exact version, filename, original byte count, lowercase SHA-512 and MD5 digests. After authenticating the file, use `wc -c`, `sha512sum` and `md5sum` inside the container to check the values.
5. Under `models`, key approvals by the exact `modelName` from `show version | json`. List approved current releases in `from_versions`. For MLAG, also list each approved mixed-version path in `mlag_compatible_from`. Supply `optimized_md5` only if independently validated for that model and release.

The controller checks local SHA-512 and size when transfer is needed. The switch checks the on-flash MD5 against the original and optional model-specific value, including previously staged files. MD5 is a transfer check. The trusted original and protected approval manifest establish provenance.

Before copying, available flash must cover two original image sizes and the reserve. An already staged image requires one additional image size plus reserve. The current boot SWI must exist and identify the running version. Unknown release formats and ambiguous release directions stop maintenance.

## Run a change

Set `VERSION` to an approved release, for example by entering it at the following prompt. Use the desired lower release for a downgrade.

```sh
read -r -p 'Approved EOS release: ' VERSION
export VERSION
make precheck LIMIT=leaf_pair_01
make stage LIMIT=leaf_pair_01
make upgrade LIMIT=leaf_pair_01
```

Staging is optional. An upgrade or downgrade also stages missing images. Review the selected hosts and type the exact operation at the approval prompt. Declining or omitting confirmation stops the operation. The first wave runs standalone switches and first peers serially. The second wave runs the remaining peers serially. A failed check stops subsequent changes across the selection.

| Target | Behavior |
| --- | --- |
| `make help` | List commands. Default when no target is given. |
| `make facts` | Display hostname, hardware model, serial number and EOS version. |
| `make plan`, `make precheck`, `make check` | Read-only snapshots and health checks. Include `VERSION` for release, space and image validation. |
| `make backup`, `make snapshot` | Capture operational state and verify running, startup and boot configuration backups. |
| `make verify`, `make verify_mlag` | Capture a new read-only baseline and verify current health. No previous run is required. |
| `make stage` | Require `LIMIT` and `VERSION`. Transfer and verify only. |
| `make upgrade`, `make downgrade` | Require `LIMIT` and `VERSION`. Verify direction, prepare all switches, reload one at a time and compare against the same run's baseline. |
| `make clean-flash` | Require `LIMIT`. Preview protected cleanup. See below. |
| `make report RUN=artifacts/<run>` | Regenerate the run reports and configuration diffs from saved evidence, without contacting switches. |

For a standalone switch use `make upgrade LIMIT=edge01`. For a rollback to an approved older release use `make downgrade LIMIT=leaf_pair_01 VERSION=<approved-release>` with the placeholder replaced. Use `LIMIT=group` or `LIMIT=host1,host2`. Omitting a limit on read-only commands selects the whole EOS inventory.

The old parity-based targets and duplicate upgrade/downgrade playbooks have been retired. The Makefile in `ansible/` forwards to the repository root. Use root-relative paths. The Ansible entry point is [eos_maintenance.yml](ansible/playbooks/eos_maintenance.yml). Use the plan operation for previews. Do not invoke an individual wave, skip tasks or override internal facts.

### What happens at each reload

1. Confirm staging and checksum. Re-read the switch and any peer. Compare against their individual baselines.
2. Issue `install source flash:<filename> reload now` once. Wait for SSH to disappear and return. Reconnect and verify CLI readiness.
3. Require the requested version, expected boot image, original physical identity and a changed boot timestamp when available. Check both peers for active MLAG, negotiation, peer and local links, active-full count, reload delay, disabled ports, configuration sanity and ISSU warnings.
4. Retry operational comparisons during convergence. If discrepancies persist, retain the last complete response and fail the run. A completed first peer is required before its partner can reload.
5. After both waves, compare the full selection again, including devices that were already current.

## Verification and backups

Before staging or reloading, the controller saves the **running, startup and boot configurations** of every selected switch in its own `before/` directory. No separate `make backup` is required. The controller reads back all three files and checks that each is a nonempty regular file with mode 0600 and a SHA-256 digest matching the captured response. If any copy fails verification, the whole selection stops before staging. The same verification runs for standalone backup and staging commands.

An upgrade or downgrade automatically writes a Markdown summary alongside the JSON and HTML reports and prints its path. For example, a run starting at 09:30:55 UTC on December 31, 2026 could produce `artifacts/20261231T093055Z-abc123/upgrade-20261231T093055Z.md`. Regenerating the summary keeps the run timestamp in the filename and updates the generation time inside the report.

The summary shows the requested and observed releases, backup verification, per-switch results, and checks performed before and after the change. Only applicable protocols are listed. A changed route or next hop can fail verification even when counts match. The phase links open the underlying JSON results. Configuration contents stay in the private backup and diff files.

If an Ansible task fails after the run directory is initialized, the workflow attempts to report the available evidence and still exits with an error. If final checks are missing, any available recovery results are labeled separately. An unreachable controller, interrupted process or missing connection can prevent automatic reporting. Use `make report RUN=artifacts/<run>` on the saved run directory to regenerate what is available.

Each switch gets its own directory under `artifacts/<UTC timestamp>-<unique suffix>/`. Directories use mode 0700 and snapshot files use mode 0600. Protect this directory as sensitive data. Keep it on encrypted storage and apply your retention policy. A failed data collection can leave an incomplete snapshot.

| File or directory | Purpose |
| --- | --- |
| `run.json`, `summary.json`, `report.html` | Intended scope, machine-readable results and local browser summary |
| `upgrade-<timestamp>.md` or `downgrade-<timestamp>.md` | Timestamped outcome and side-by-side check results |
| `failure.json` | Failed task name when Ansible handles an upgrade or downgrade error |
| `<host>/before/`, `<host>/after/` | Original baseline and final comparison |
| `<host>/ready-<switch>/`, `<host>/recovered-<switch>/` | Checks immediately before and after that switch reloads, including its peer |
| `running.cfg`, `startup.cfg`, `boot.cfg` | Separate running, startup and raw flash boot configuration backups |
| `state.json` | Original non-configuration command responses |
| `report.json` | Normalized metrics, totals, problems, added/lost identities and before/after values |
| `running.diff` | Private unified configuration diff generated with the summary. Display headers may differ. |

The comparisons ignore changing counters, ages and ordering. A change in any tracked identity or value fails verification, including new routes. A stable total alone cannot hide a replaced prefix. Plan for expected topology changes separately. Full tables are collected in memory, so test resource use before targeting large Internet routing tables.

| Check | Compared data |
| --- | --- |
| Interfaces | Link status by interface name and errdisabled state |
| Port channels | Status and sorted active/inactive member names |
| IPv4 routes, optional IPv6 | VRF and prefix, route type, action and sorted next hops with interfaces |
| BGP | VRF, neighbor, Established state and advertised session family states when present |
| OSPFv2 | VRF, process, router ID, interface when reported and adjacency states. Stable two-way neighbors are allowed. |
| Configuration | Running versus startup and original versus current after excluding EOS comment headers and blank lines |
| Hardware | Temperature, cooling and power supply states |
| Additional evidence | IP interface summary, STP blocked ports and MLAG interface output saved for manual review |

BGP and OSPFv2 commands are selected independently from the running configuration. The original query list stays in use after reboot, so a missing protocol cannot silently remove its own checks. An empty neighbor set is compared as empty. This workflow does not infer expected neighbors from design intent.

### Recovery and cleanup

On failure, stop other maintenance activity. Check the recap and the failed phase's `report.json`. If needed, regenerate the report. Check the console, boot path, flash, running release and peer health. Keep the surviving peer in service. Restore a known-good version and configuration through your tested recovery procedure if needed. Review private diffs before restoring a backup. Resolve any running/startup differences manually. The playbook never runs an unconditional `write memory`.

After recovery, rerun precheck for the entire original selection and review the earlier snapshots. A new run takes a new baseline. Already compliant devices are checked without another reload. A new baseline cannot prove that an earlier regression was fixed.

Cleanup is separate from upgrades. Set per-host `eos_rollback_image` to an existing previous image and supply `VERSION` to protect the intended target. No candidates are returned without both protections. Only older versioned EOS SWIs can qualify. The current release, boot file, rollback image and target are excluded. Preview first. Deletion requires an explicit `DELETE` filename and confirmation of that exact name. For multiple selected switches, set `DELETE_HOST` (`eos_delete_host`) to one inventory hostname. For MLAG, keep both peers in `LIMIT`. The play rechecks flash contents and the boot path immediately before deleting one file on one device.

## Settings reference

Defaults live in [the role](ansible/roles/eos/defaults/main.yml), [group variables](ansible/group_vars/HOME_LAB_EOS.yml) and [ansible.cfg](ansible/ansible.cfg). Set site-specific values in inventory variables. Make passes operation, version and deletion selection as extra variables.

| Setting | Default and meaning |
| --- | --- |
| `INVENTORY`, `LIMIT`, `VAULT` | `ansible/inventory.yml`, all EOS hosts for reads, no encrypted variables file |
| `eos_operation`, `eos_version`, `eos_delete_image` | `plan`, empty, empty. Exposed via Make target, `VERSION`, `DELETE` |
| `ansible_host`, `ansible_port` | Management address or inventory name, TCP 22 |
| `ansible_network_os`, `ansible_connection`, `ansible_network_cli_ssh_type` | `arista.eos.eos`, `ansible.netcommon.network_cli`, `libssh` |
| `ansible_become`, `ansible_become_method` | Enabled with `enable` |
| `mlag_peer`, `upgrade_order` | Unset for standalone, reciprocal name and integer 1 or 2 for pairs |
| `eos_image_directory`, `eos_release_directory` | Controller paths under `ansible/eos_images/` and `ansible/releases/` |
| `eos_artifact_directory` | Repository `artifacts/` on the controller. Use a shared value for a selection. |
| `eos_flash_reserve_mb`, `eos_rollback_image` | 240 MiB free space margin, no default rollback filename |
| `eos_transfer_timeout`, `eos_reboot_timeout` | 1,200 seconds for long image operations and 1,200 seconds per SSH transition or CLI retry budget |
| `eos_recovery_timeout`, `eos_poll_interval` | 1,800 and 15 seconds. Retry budgets exclude actual command execution time. |
| `eos_check_ipv6`, `eos_check_environment` | IPv6 routes off, chassis checks on. Disable chassis checks only on platforms without those sensors. |
| `forks`, `command_timeout`, `connect_timeout` | 10 parallel workers outside rolling changes, 90-second CLI command timeout, 30-second connection timeout |
| Controller policy | Host key verification enabled, unknown patterns and duplicate YAML keys rejected, retry files disabled |

## Development

```sh
make syntax
make lint
make test
make integration
pre-commit install
pre-commit run --all-files
```

Integration tests use temporary inventories, simulated EOS output and real Ansible task scheduling and artifact writes. They require the pinned collections. They never use the lab inventory. Test real SCP, command output shapes, AAA, hardware reload behavior and convergence in a representative lab before production. The CI workflow runs validation and isolated integration tests.

The first pre-commit run downloads hook dependencies. The Python constraints capture the tested development image. Refresh them in a clean Python 3.13 build when changing requirements, rebuild both image targets and rerun validation.
