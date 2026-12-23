# SPDX-FileCopyrightText: Copyright © 2026, Jared W. Cook
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Protect the guest creation boundary and fixture identity."""

import base64
import contextlib
import hashlib
import io
import json
import os
import runpy
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import yaml
from jinja2 import Environment, StrictUndefined
from jinja2.nativetypes import NativeEnvironment

ROLE = Path(__file__).resolve().parents[1] / "roles/libvirt_guest"


def test_guest_creation_is_opt_in() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_create_approved"] is False
    assert defaults["libvirt_guest_network"] == ""
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert main[1]["when"] == [
        "libvirt_guest_create_approved | bool",
        "not ansible_check_mode",
        'libvirt_guest_state == "present"',
        'libvirt_guest_os == "ubuntu"',
    ]
    assert main[2]["when"][:3] == main[1]["when"][:3], "Windows creation is opt-in the same way"


def test_guest_uses_explicit_network_and_no_host_devices() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    argv = tasks[-1]["vars"]["libvirt_guest_create_argv"]
    assert argv[0] == "virt-install"
    assert "--cloud-init" in argv
    assert "--network" in argv
    assert "'none'" in argv[argv.index("--network") + 1]
    for forbidden in ("--autostart", "--hostdev", "--filesystem", "--redirdev"):
        assert forbidden not in argv


def test_fixture_cloud_init_uses_key_only() -> None:
    environment = Environment(undefined=StrictUndefined, autoescape=False)
    environment.filters["to_json"] = json.dumps
    environment.filters["b64encode"] = lambda value: base64.b64encode(
        value.encode()
    ).decode()
    key = "ssh-ed25519 " + "A" * 68
    template = environment.from_string(
        (ROLE / "templates/user-data.yml.j2").read_text()
    )
    rendered = yaml.safe_load(template.render(libvirt_guest_ssh_public_key=key))
    assert rendered["disable_root"] is True
    assert rendered["ssh_pwauth"] is False
    assert rendered["users"][0]["lock_passwd"] is True
    assert rendered["users"][0]["ssh_authorized_keys"] == [key]
    assert "passwd" not in rendered["users"][0]
    assert len(rendered["users"]) == 1
    assert rendered["users"][0]["name"] == "fixture-admin"
    assert "groups" not in rendered["users"][0]
    assert "primary_group" not in rendered["users"][0]


@pytest.mark.parametrize(
    ("vendor", "nested", "enabled", "expected"),
    [
        ("AMD", "false", "0", "host-passthrough,disable=svm"),
        ("Intel", "false", "N", "host-passthrough,disable=vmx"),
        ("AMD", "true", "1", "host-passthrough,require=svm"),
        ("Intel", "true", "Y", "host-passthrough,require=vmx"),
        ("AMD", "true", "0", None),
        ("Intel", "true", "N", None),
        ("Other", "false", "1", None),
        ("AMD", "invalid", "1", None),
    ],
)
def test_explicit_cpu_policy(
    vendor: str, nested: str, enabled: str, expected: str | None
) -> None:
    tasks = yaml.safe_load((ROLE / "tasks/configure/01_cpu_policy.yml").read_text())
    task = next(t for t in tasks if t.get("register") == "libvirt_guest_cpu_policy")
    source = task["ansible.builtin.command"]["argv"][2]
    buffer = io.StringIO()
    xml = f"<capabilities><host><cpu><vendor>{vendor}</vendor></cpu></host></capabilities>"
    with (
        patch.object(sys, "argv", ["policy", nested, "qemu:///system"]),
        patch.object(subprocess, "check_output", return_value=xml),
        patch.object(Path, "is_file", return_value=True),
        patch.object(Path, "read_text", return_value=enabled),
        contextlib.redirect_stdout(buffer),
    ):
        if expected is None:
            with pytest.raises(SystemExit):
                exec(compile(source, "cpu-policy", "exec"), {})
        else:
            exec(compile(source, "cpu-policy", "exec"), {})
            assert buffer.getvalue().strip() == expected
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_nested_virtualization"] is False
    assert defaults["libvirt_guest_ubuntu_version"] == "24.04"
    argv = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())[-1]["vars"][
        "libvirt_guest_create_argv"
    ]
    assert argv[argv.index("--cpu") + 1] == "{{ libvirt_guest_cpu_policy.stdout }}"


def test_prepared_disk_checks_precede_boot() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    names = [task["name"] for task in tasks]
    stat_idx = names.index(
        "Inspect the newly prepared guest disk without following symlinks"
    )
    identity_idx = names.index("Require an independent regular guest disk")
    image_idx = names.index("Inspect the prepared guest disk format and capacity")
    guard_idx = names.index(
        "Require a standalone guest disk with exact reviewed capacity"
    )
    render_idx = names.index("Render dedicated guest cloud initialization")
    assert stat_idx < identity_idx < image_idx < guard_idx < render_idx < len(tasks) - 1
    assert tasks[stat_idx]["ansible.builtin.stat"]["follow"] is False
    assert tasks[stat_idx]["ansible.builtin.stat"]["get_checksum"] is False
    assert tasks[image_idx]["ansible.builtin.command"]["argv"] == [
        "qemu-img",
        "info",
        "-f",
        "qcow2",
        "--output=json",
        "{{ libvirt_guest_disk }}",
    ]
    identity = tasks[identity_idx]["ansible.builtin.assert"]["that"]
    for condition in (
        "isreg",
        "islnk",
        "uid == 0",
        "nlink == 1",
        "inode",
        "mode is match",
    ):
        assert any(condition in check for check in identity)
    image = tasks[guard_idx]["ansible.builtin.assert"]["that"]
    for condition in (
        "qcow2",
        "backing-filename",
        "data-file",
        "encrypted",
        "virtual-size",
    ):
        assert any(condition in check for check in image)
    assert "when" not in tasks[identity_idx]
    assert "when" not in tasks[guard_idx]


def test_define_only_preserves_existing_start_contract() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    assert defaults["libvirt_guest_define_only"] is False
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    assert tasks[-2]["ansible.builtin.include_tasks"] == "define_networkless.yml"
    assert tasks[-2]["when"] == "libvirt_guest_define_only | bool"
    assert tasks[-1]["when"] == "not libvirt_guest_define_only | bool"
    plan = yaml.safe_load((ROLE / "tasks/state/define_networkless.yml").read_text())
    commands = [
        task["ansible.builtin.command"]["argv"]
        for task in plan
        if "ansible.builtin.command" in task
    ]
    preview = next(command for command in commands if command[0] == "virt-install")
    assert "--dry-run" in preview and "--print-xml" in preview
    assert preview[preview.index("--network") + 1] == "none"
    assert preview[preview.index("--channel") + 1] == "none"
    assert "--cloud-init" not in preview
    assert any(command[0] == "cloud-localds" for command in commands)
    assert any("define" in command and "--validate" in command for command in commands)
    assert all(
        "start" not in command and "autostart" not in command for command in commands
    )
    checks = [
        task
        for task in plan
        if task.get("ansible.builtin.include_tasks") == "validate_definition.yml"
    ]
    assert len(checks) == 2
    assert any("libvirt_guest_reviewed_uuid" in str(task) for task in plan)


DEFINITION_XML = """<domain type="kvm">
  <name>agent-inner-boot-test</name>
  <uuid>8ce013ef-9220-47d2-9c9b-2a3268ed1188</uuid>
  <memory unit="KiB">2097152</memory>
  <currentMemory unit="KiB">2097152</currentMemory>
  <vcpu>2</vcpu>
  <os><type arch="x86_64">hvm</type><boot dev="hd"/></os>
  <cpu mode="host-passthrough"><feature name="svm" policy="disable"/></cpu>
  <devices>
    <emulator>/usr/bin/qemu-system-x86_64</emulator>
    <disk type="file" device="disk">
      <driver name="qemu" type="qcow2"/>
      <source file="/var/lib/libvirt/images/agent-inner-boot-test/disk.qcow2"/>
      <target dev="vda" bus="virtio"/><backingStore/>
    </disk>
    <disk type="file" device="cdrom">
      <driver name="qemu" type="raw"/>
      <source file="/var/lib/libvirt/images/agent-inner-boot-test/seed.iso"/>
      <target dev="sda" bus="sata"/><readonly/>
    </disk>
    <serial type="pty"><target port="0"/></serial>
    <console type="pty"><target type="serial" port="0"/></console>
    <controller type="pci" index="0"/>
    <rng model="virtio"><backend model="random">/dev/urandom</backend></rng>
  </devices>
</domain>"""


@pytest.mark.parametrize(
    ("original", "replacement"),
    [
        ("</devices>", '<interface type="user"/></devices>'),
        ("</devices>", '<hostdev mode="subsystem"/></devices>'),
        ("</devices>", '<filesystem type="mount"/></devices>'),
        ("</devices>", '<channel type="unix"/></devices>'),
        ("</devices>", '<vsock model="virtio"/></devices>'),
        ("</devices>", '<graphics type="vnc"/></devices>'),
        (
            "<backingStore/>",
            '<backingStore type="file"><source file="/tmp/other"/></backingStore>',
        ),
        ("/agent-inner-boot-test/disk.qcow2", "/other/disk.qcow2"),
        ("<readonly/>", ""),
        ('type="qcow2"', 'type="raw"'),
        ('bus="virtio"', 'bus="sata"'),
        ('policy="disable"', 'policy="require"'),
        ("<vcpu>2", "<vcpu>8"),
        ("2097152", "4194304"),
        ("/dev/urandom", "/tmp/random"),
        ('<console type="pty">', '<console type="tcp">'),
        ('<boot dev="hd"/>', "<kernel>/tmp/kernel</kernel>"),
        ("<name>agent-inner-boot-test", "<name>agent-other"),
        (
            "</domain>",
            '<qemu:commandline xmlns:qemu="http://libvirt.org/schemas/domain/qemu/1.0"/></domain>',
        ),
    ],
)
def test_networkless_definition_rejects_unreviewed_devices(
    original: str, replacement: str
) -> None:
    module = runpy.run_path(str(ROLE / "files/validate_networkless_domain.py"))
    spec = module["Definition"](
        "agent-inner-boot-test",
        "/var/lib/libvirt/images/agent-inner-boot-test/disk.qcow2",
        "/var/lib/libvirt/images/agent-inner-boot-test/seed.iso",
        2,
        2048,
        "host-passthrough,disable=svm",
    )
    assert (
        module["validate"](DEFINITION_XML, spec)
        == "8ce013ef-9220-47d2-9c9b-2a3268ed1188"
    )
    assert original in DEFINITION_XML
    with pytest.raises(ValueError):
        module["validate"](DEFINITION_XML.replace(original, replacement), spec)


@pytest.mark.parametrize(
    "missing",
    ["cloud-localds", "virt-xml-validate", "xmllint", "isoinfo", "xorriso", None],
)
def test_definition_tools_preflight(missing: str | None) -> None:
    tasks = yaml.safe_load((ROLE / "tasks/preflight/02_inputs.yml").read_text())
    task = next(
        t
        for t in tasks
        if t["name"] == "Check offline definition tooling before preparing storage"
    )
    assert tasks.index(task) < next(
        i
        for i, t in enumerate(tasks)
        if t["name"] == "Require canonical source image path"
    )
    assert task["when"] == "libvirt_guest_define_only | bool"
    assert task["changed_when"] is False and task["check_mode"] is False
    source = task["ansible.builtin.command"]["argv"][2]
    with (
        patch.object(
            shutil,
            "which",
            side_effect=lambda tool: None if tool == missing else "/usr/bin/" + tool,
        ),
        patch.object(Path, "is_file", return_value=True),
        patch.object(subprocess, "run") as probe,
    ):
        if missing is None:
            exec(compile(source, "definition-tools", "exec"), {})
            probe.assert_called_once_with(["xmllint", "--version"], check=True)
        else:
            with pytest.raises(SystemExit, match=missing):
                exec(compile(source, "definition-tools", "exec"), {})
            probe.assert_not_called()


def test_missing_definition_schema_rejected() -> None:
    tasks = yaml.safe_load((ROLE / "tasks/preflight/02_inputs.yml").read_text())
    task = next(
        t
        for t in tasks
        if t["name"] == "Check offline definition tooling before preparing storage"
    )
    with (
        patch.object(shutil, "which", return_value="/usr/bin/tool"),
        patch.object(Path, "is_file", return_value=False),
        patch.object(subprocess, "run") as probe,
        pytest.raises(SystemExit, match="Missing Libvirt domain schema"),
    ):
        exec(
            compile(
                task["ansible.builtin.command"]["argv"][2], "definition-tools", "exec"
            ),
            {},
        )
    probe.assert_not_called()


@pytest.mark.parametrize(
    ("audio", "allowed"),
    [
        ('<audio id="1" type="none"/>', True),
        ('<audio id="1" type="file" path="/tmp/audio"/>', False),
        ('<audio id="1" type="none"><input/></audio>', False),
        ('<audio id="2" type="none"/>', False),
        ('<audio id="1" type="none"/><audio id="1" type="none"/>', False),
    ],
)
def test_only_disabled_audio_backend_accepted(audio: str, allowed: bool) -> None:
    module = runpy.run_path(str(ROLE / "files/validate_networkless_domain.py"))
    spec = module["Definition"](
        "agent-inner-boot-test",
        "/var/lib/libvirt/images/agent-inner-boot-test/disk.qcow2",
        "/var/lib/libvirt/images/agent-inner-boot-test/seed.iso",
        2,
        2048,
        "host-passthrough,disable=svm",
    )
    xml = DEFINITION_XML.replace("</devices>", audio + "</devices>")
    if allowed:
        assert module["validate"](xml, spec) == "8ce013ef-9220-47d2-9c9b-2a3268ed1188"
    else:
        with pytest.raises(ValueError, match="audio"):
            module["validate"](xml, spec)


def test_worker_seed_only_contains_fixed_unprivileged_probe() -> None:
    environment = Environment(undefined=StrictUndefined, autoescape=False)
    environment.filters["to_json"] = json.dumps
    environment.filters["b64encode"] = lambda value: base64.b64encode(
        value.encode()
    ).decode()
    sources = {
        "worker_probe.py": (ROLE / "files/worker_probe.py").read_text(),
        "worker_probe_report.py": (ROLE / "files/worker_probe_report.py").read_text(),
    }

    def lookup(plugin: str, path: str) -> str:
        assert plugin == "ansible.builtin.file"
        assert Path(path).parent == ROLE / "files"
        return sources[Path(path).name]

    template = environment.from_string(
        (ROLE / "templates/user-data.yml.j2").read_text()
    )
    rendered = template.render(
        libvirt_guest_ssh_public_key="ssh-ed25519 " + "A" * 68,
        libvirt_guest_worker_probe_nonce="a" * 64,
        role_path=str(ROLE),
        lookup=lookup,
    )
    config = yaml.safe_load(rendered)
    assert "# cookscodeinc-worker-probe: " + "a" * 64 in rendered
    assert len(config["write_files"]) == 2
    for file, name, mode, path in zip(
        config["write_files"],
        sources,
        ("0444", "0400"),
        (
            "/usr/local/lib/cookscodeinc-worker-probe.py",
            "/usr/local/lib/cookscodeinc-worker-probe-report.py",
        ),
        strict=True,
    ):
        assert file["owner"] == "root:root"
        assert file["permissions"] == mode
        assert file["path"] == path
        assert base64.b64decode(file["content"]).decode() == sources[name]
    assert config["runcmd"] == [
        [
            "/usr/bin/python3",
            "-I",
            "/usr/local/lib/cookscodeinc-worker-probe-report.py",
            "a" * 64,
        ]
    ]
    ordinary = yaml.safe_load(
        template.render(
            libvirt_guest_ssh_public_key="ssh-ed25519 " + "A" * 68,
            libvirt_guest_worker_probe_nonce="",
            role_path=str(ROLE),
            lookup=lookup,
        )
    )
    assert "write_files" not in ordinary and "runcmd" not in ordinary
    assert config["package_update"] is False
    assert config["package_upgrade"] is False


def test_fixed_worker_probe_computation() -> None:
    module = runpy.run_path(str(ROLE / "files/worker_probe.py"))
    probe = module["probe"]
    nonce = "a" * 64
    expected = (
        "COOKSCODEINC_WORKER_PROBE_V1 "
        + nonce
        + " "
        + hashlib.sha256(("offline-worker-v1:" + nonce).encode("ascii")).hexdigest()
    )
    with (
        patch("os.getuid", return_value=65534),
        patch("os.geteuid", return_value=65534),
        patch("os.getgid", return_value=65534),
        patch("os.getegid", return_value=65534),
        patch("os.getgroups", return_value=[65534]),
        patch("socket.if_nameindex", return_value=[(1, "lo")]),
    ):
        assert probe(nonce) == expected
        with pytest.raises(ValueError):
            probe("invalid")
        with patch("os.geteuid", return_value=0), pytest.raises(ValueError):
            probe(nonce)
        with (
            patch("socket.if_nameindex", return_value=[(1, "lo"), (2, "eth0")]),
            pytest.raises(ValueError),
        ):
            probe(nonce)


@pytest.mark.parametrize(
    "mode",
    [
        "success",
        "invalid_nonce",
        "nonroot",
        "wrong_result",
        "worker_failed",
        "not_character",
        "not_terminal",
        "short_write",
    ],
)
def test_fixed_worker_reporter_is_bounded(
    mode: str, capsys: pytest.CaptureFixture[str]
) -> None:

    module = runpy.run_path(str(ROLE / "files/worker_probe_report.py"))
    nonce = "a" * 64
    line = (
        "COOKSCODEINC_WORKER_PROBE_V1 "
        + nonce
        + " "
        + hashlib.sha256(("offline-worker-v1:" + nonce).encode()).hexdigest()
        + "\n"
    ).encode()
    with (
        patch("os.geteuid", return_value=1000 if mode == "nonroot" else 0),
        patch(
            "subprocess.run",
            return_value=SimpleNamespace(
                stdout=b"unexpected\n" if mode == "wrong_result" else line,
            ),
            side_effect=(
                subprocess.CalledProcessError(1, "worker")
                if mode == "worker_failed"
                else None
            ),
        ) as run,
        patch("os.open", return_value=19) as open_device,
        patch(
            "os.fstat",
            return_value=SimpleNamespace(
                st_mode=stat.S_IFREG if mode == "not_character" else stat.S_IFCHR,
            ),
        ),
        patch("os.isatty", return_value=mode != "not_terminal"),
        patch(
            "os.write", return_value=1 if mode == "short_write" else len(line) + 1
        ) as write,
        patch("os.close") as close,
    ):
        if mode == "success":
            module["report"](nonce)
            write.assert_called_once_with(19, b"\n" + line)
            assert capsys.readouterr().out == line.decode()
        else:
            with pytest.raises((ValueError, subprocess.CalledProcessError)):
                module["report"]("bad" if mode == "invalid_nonce" else nonce)
        if mode in ("invalid_nonce", "nonroot"):
            run.assert_not_called()
        else:
            run.assert_called_once_with(
                [
                    "/usr/sbin/runuser",
                    "-u",
                    "nobody",
                    "--",
                    "/usr/bin/python3",
                    "-I",
                    "/usr/local/lib/cookscodeinc-worker-probe.py",
                    nonce,
                ],
                check=True,
                stdout=subprocess.PIPE,
                timeout=15,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
            )
        if mode in ("success", "not_character", "not_terminal", "short_write"):
            open_device.assert_called_once_with(
                "/dev/ttyS0", os.O_WRONLY | os.O_NOCTTY | os.O_NOFOLLOW | os.O_NONBLOCK
            )
            close.assert_called_once_with(19)
        else:
            open_device.assert_not_called()
            close.assert_not_called()
        if mode not in ("success", "short_write"):
            write.assert_not_called()


def test_connected_reboot_policy_is_explicit_and_opt_in() -> None:
    defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
    specs = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text())
    option = specs["argument_specs"]["main"]["options"]["libvirt_guest_stop_on_reboot"]
    assert defaults["libvirt_guest_stop_on_reboot"] is option["default"] is False
    tasks = yaml.safe_load((ROLE / "tasks/state/install.yml").read_text())
    argv = tasks[-1]["vars"]["libvirt_guest_create_argv"]
    expression = tasks[-1]["ansible.builtin.command"]["argv"]
    template = NativeEnvironment(undefined=StrictUndefined).from_string(expression)
    for stop, suffix in ((False, []), (True, ["--events", "on_reboot=destroy"])):
        assert (
            template.render(
                libvirt_guest_create_argv=argv, libvirt_guest_stop_on_reboot=stop
            )
            == argv + suffix
        )
    validate = yaml.safe_load((ROLE / "tasks/preflight/02_inputs.yml").read_text())
    conditions = validate[0]["ansible.builtin.assert"]["that"]
    assert "libvirt_guest_stop_on_reboot is boolean" in conditions
    assert any(
        "not libvirt_guest_stop_on_reboot" in condition
        and "not libvirt_guest_nested_virtualization" in condition
        and "not libvirt_guest_define_only" in condition
        for condition in conditions
    )


@pytest.mark.parametrize(
    ("memory_mib", "allowed"),
    [(2047, False), (24576, True), (32768, True), (32769, False)],
)
def test_memory_of_a_new_guest_is_bounded(
    tmp_path: Path, memory_mib: int, allowed: bool
) -> None:
    """The role's own input check through ansible-playbook."""
    ansible = shutil.which("ansible-playbook")
    assert ansible, "ansible-playbook is a test dependency"
    check = yaml.safe_load((ROLE / "tasks/preflight/02_inputs.yml").read_text())[0]
    variables = {
        **yaml.safe_load((ROLE / "defaults/main.yml").read_text()),
        "libvirt_guest_image_path": "/var/lib/libvirt/images/example.qcow2",
        "libvirt_guest_image_sha256": "0" * 64,
        "libvirt_guest_ssh_public_key": "ssh-ed25519 " + "A" * 68,
        "libvirt_guest_memory_mib": memory_mib,
        "ansible_facts": {"os_family": "Debian", "architecture": "x86_64"},
    }
    book = [{"hosts": "localhost", "gather_facts": False, "tasks": [check]}]
    (tmp_path / "play.yml").write_text(yaml.safe_dump(book))
    (tmp_path / "vars.json").write_text(json.dumps(variables))
    done = subprocess.run(
        [ansible, "-i", "localhost,", "-c", "local", "-e", "@vars.json", "play.yml"],
        cwd=tmp_path,
        env={
            **os.environ,
            "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp"),
            "ANSIBLE_NOCOLOR": "1",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert (done.returncode == 0) is allowed, done.stdout + done.stderr
    if not allowed:
        assert "Assertion failed" in done.stdout
        assert "libvirt_guest_memory_mib | int >= 2048" in done.stdout
