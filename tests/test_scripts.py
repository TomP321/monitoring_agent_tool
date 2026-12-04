"""Host preparation and deploy dispatch, with no host changes or SSH connections."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "scripts"


class ScriptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        for name in ("scp", "ssh"):
            command = self.bin / name
            command.write_text(f'#!/bin/sh\nprintf "{name}: %s\\n" "$@"\n')
            command.chmod(0o755)
        for name in (
            "docker",
            "curl",
            "apt-get",
            "systemctl",
            "groupadd",
            "useradd",
            "usermod",
            "install",
            "ufw",
            "runuser",
        ):
            command = self.bin / name
            command.write_text("#!/bin/sh\nexit 91\n")
            command.chmod(0o755)
        command = self.bin / "id"
        command.write_text('#!/bin/sh\nprintf "%s\\n" "$TEST_UID"\n')
        command.chmod(0o755)
        self.env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", TEST_UID="0")

    def run_script(self, name, *args):
        return subprocess.run(["bash", str(ROOT / name), *args], env=self.env, text=True, capture_output=True)

    def test_setup_refuses_nonroot_remote_and_copies_only_itself_to_root(self):
        result = self.run_script("setup.sh", "ubuntu@fixture")
        self.assertEqual(result.returncode, 1)
        self.assertIn("requires root@VPS", result.stderr)
        self.assertEqual(result.stdout, "")
        result = self.run_script("setup.sh", "root@fixture", "--no-firewall")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scp: root@fixture:setup.sh", result.stdout)
        self.assertIn("ssh: bash setup.sh --no-firewall", result.stdout)
        self.assertNotIn("deploy.sh", result.stdout)

    def test_deploy_refuses_root_without_remote_or_local_setup(self):
        for args in ((), ("root@fixture",)):
            with self.subTest(args=args):
                result = self.run_script("deploy.sh", *args)
                self.assertEqual(result.returncode, 1)
                self.assertIn("prepare the host with setup.sh as root, then deploy as riskapp", result.stderr)
                self.assertEqual(result.stdout, "")

    def test_deploy_remote_copies_no_setup_script(self):
        result = self.run_script("deploy.sh", "riskapp@fixture", "--dir", "/home/riskapp/fixture")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("scp: " + str(ROOT / "deploy.sh"), result.stdout)
        self.assertIn("ssh: riskapp@fixture", result.stdout)
        self.assertNotIn("setup.sh", result.stdout)

    def test_deploy_usage_and_removed_options(self):
        result = self.run_script("deploy.sh", "--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("[riskapp@VPS] [--dir DIR] [--no-test]", result.stderr)
        for flags in (("--domain", "example.org"), ("--email", "a@example.org"), ("--headless",), ("--gpu",)):
            with self.subTest(flags=flags):
                result = self.run_script("deploy.sh", "riskapp@fixture", *flags)
                self.assertEqual(result.returncode, 2)
                self.assertIn("unknown option", result.stderr)
                self.assertNotIn("scp:", result.stdout)

    def test_deploy_without_env_writes_template_and_fails(self):
        body = (ROOT / "deploy.sh").read_text().rsplit('\nmain "$@"', 1)[0]
        directory = self.bin / "deployment"
        fixture = """
requirements() {
    CTL="$FIXTURE_CTL"
}
main --dir "$FIXTURE_DIR" --no-test
"""
        ctl = ROOT.parent / "sandbox" / "sandboxctl"
        result = subprocess.run(
            ["bash", "-c", body + "\n" + fixture],
            env=dict(self.env, TEST_UID="10001", FIXTURE_CTL=str(ctl), FIXTURE_DIR=str(directory)),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"fill {directory}/.env (SERVER_NAME, CERTBOT_EMAIL", result.stderr)
        self.assertIn("fill .env, run again", result.stdout)
        self.assertIn("FAIL", result.stdout)
        self.assertEqual([p.name for p in directory.iterdir()], [".env"])

    def test_deploy_configured_paths_and_dns_warning(self):
        body = (ROOT / "deploy.sh").read_text().rsplit('\nmain "$@"', 1)[0]
        directory = self.bin / "deployment"
        directory.mkdir()
        (directory / ".env").write_text('SERVER_NAME="fixture.example" # domain\nHTTPS_PORT=8443\n')
        fixture = """
requirements() { CTL=fixture; }
python3() { printf 'ctl: %s\\n' "$*"; }
curl() {
    printf 'probe: %s\\n' "${@: -1}" >&2
    case "${@: -1}" in https://127.0.0.1:8443/healthz) printf 200 ;; *) printf 000 ;; esac
}
docker() { echo "proxy Up"; }
main --dir "$FIXTURE_DIR" --no-test
"""
        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    (directory / "compose.yaml").touch()
                result = subprocess.run(
                    ["bash", "-c", body + "\n" + fixture],
                    env=dict(self.env, TEST_UID="10001", FIXTURE_DIR=str(directory)),
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                command = f"start {directory}" if existing else f"init {directory} --start"
                self.assertIn(f"ctl: fixture {command}", result.stdout)
                self.assertIn("https domain", result.stdout)
                self.assertIn("WARN", result.stdout)
                self.assertIn("probe: https://127.0.0.1:8443/healthz", result.stderr)
                self.assertIn("probe: https://fixture.example:8443/healthz", result.stderr)

    def test_setup_refuses_conflicting_accounts(self):
        body = (ROOT / "setup.sh").read_text().rsplit('\nmain "$@"', 1)[0]
        fake_accounts = """
getent() {
    case "$1:$2" in
        passwd:riskapp) [[ "$ACCOUNT" == riskapp ]] || return 2 ;;
        passwd:10001) [[ "$ACCOUNT_UID" == 10001 ]] || return 2 ;;
        group:riskapp) [[ "$GROUP" == riskapp ]] || return 2 ;;
        group:10001) [[ "$GROUP_GID" == 10001 ]] || return 2 ;;
        *) return 2 ;;
    esac
    if [[ "$1" == passwd ]]; then
        printf '%s:x:%s:%s::/home/fixture:/bin/bash\\n' "$ACCOUNT" "$ACCOUNT_UID" "$ACCOUNT_GID"
    else
        printf '%s:x:%s:\\n' "$GROUP" "$GROUP_GID"
    fi
}
id() {
    case "$1" in -u) echo "$ACCOUNT_UID";; -g) echo "$ACCOUNT_GID";; esac
}
check_account
echo validated
"""
        for account, uid, gid, group, group_gid, expected in (
            ("riskapp", "10001", "10001", "riskapp", "10001", ""),
            ("riskapp", "1000", "10001", "riskapp", "10001", "another UID or GID"),
            ("riskapp", "10001", "1000", "riskapp", "10001", "another UID or GID"),
            ("other", "10001", "1000", "riskapp", "10001", "UID 10001 belongs to other"),
            ("other", "1000", "1000", "riskapp", "1000", "another GID"),
            ("other", "1000", "1000", "other", "10001", "GID 10001 belongs to other"),
            ("other", "1000", "1000", "other", "1000", ""),
        ):
            with self.subTest(account=account, uid=uid, gid=gid, group=group, group_gid=group_gid):
                result = subprocess.run(
                    ["bash", "-c", body + "\n" + fake_accounts],
                    env=dict(
                        self.env, ACCOUNT=account, ACCOUNT_UID=uid, ACCOUNT_GID=gid, GROUP=group, GROUP_GID=group_gid
                    ),
                    text=True,
                    capture_output=True,
                )
                if expected:
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(expected, result.stderr)
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, "validated\n")
