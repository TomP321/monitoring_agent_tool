"""sandboxctl: the parts of `test` that need no sandbox."""

import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "sandbox" / "src"))

from sandboxctl import VERSION
from sandboxctl.configuration import Configuration
from sandboxctl.deployment import (
    ApiKey,
    Deployment,
    edit_env,
    keys_path,
    launcher_token,
    read_env,
    read_keys,
    write_keys,
)
from sandboxctl.engine import worker_limits
from sandboxctl.images import PUBLIC_IMAGE, ImageKind, pick_image, variant_tag
from sandboxctl.testing.jobs import TESTS, sales_csv
from sandboxctl.testing.results import ResultStatus, check_result, run_test, test_message


def result(answer, files, head="Task t-20261202-150345-2b97 · claude · message 1 · answer · ~$0.12 at API prices"):
    listing = [f"Files in out/ ({len(files)}):"] + [
        f"  {n}  {size}  https://localhost/files/home/x/{n}" for n, size in files
    ]
    return "\n".join([head, "", answer, ""] + (listing if files else ["No files in out/."]) + ["", "Continue with ..."])


class TestJobs(unittest.TestCase):
    def test_audit_uses_platform_for_every_inspection(self) -> None:
        from sandboxctl.audit import audit

        with (
            patch("sandboxctl.audit.discover_engine"),
            patch("sandboxctl.audit.identity", return_value=[]),
            patch(
                "sandboxctl.audit.engine_capture",
                side_effect=[
                    Mock(returncode=0, stdout='[{"Config":{"User":"agent"}}]'),
                    Mock(stdout=""),
                    Mock(stdout="== end"),
                    Mock(stdout="123"),
                ],
            ) as capture,
        ):
            self.assertEqual(audit(Configuration({}), "fixture", platform="linux/arm64"), 0)
        self.assertEqual(capture.call_count, 4)
        for call in capture.call_args_list:
            args = call.args
            self.assertIn("--platform", args)
            self.assertEqual(args[args.index("--platform") + 1], "linux/arm64")

    def test_ten_jobs_each_with_files_to_check(self):
        self.assertEqual(len(TESTS), 10)
        self.assertEqual(len({t.name for t in TESTS}), 10)
        for t in TESTS:
            self.assertTrue(t.files, t.name)
            self.assertIn("out/", test_message(t, desktop=True))

    def test_headless_message_does_not_ask_for_the_desktop(self):
        for t in TESTS:
            self.assertNotIn("on the desktop", test_message(t, desktop=False), t.name)
        self.assertIn("on the desktop", test_message(TESTS[3], desktop=True))

    def test_answer_and_files_pass(self):
        t = TESTS[0]
        answer, files, problems = check_result(
            t,
            result(
                "The roots are −1,8793852416, 0,3472963553 and 1,5320888862.",
                [("plot.png", "44.1 KB"), ("solution.md", "2.2 KB")],
            ),
        )
        self.assertEqual(problems, [])
        self.assertEqual(files, [("plot.png", "44.1 KB"), ("solution.md", "2.2 KB")])
        self.assertTrue(answer.startswith("The roots"))

    def test_cubic_root_signs(self) -> None:
        check = TESTS[0].check
        self.assertIsNone(check("1.5320888862, 0.3472963553 and −1.8793852416"))
        self.assertIsNone(check("1.5320888862,0.3472963553,-1.8793852416"))
        for answer in (
            "1.5320888862, 0.3472963553 and 1.8793852416",
            "-1.5320888862, 0.3472963553 and -1.8793852416",
            "1.5320888862, -0.3472963553 and -1.8793852416",
        ):
            with self.subTest(answer=answer):
                self.assertIsNotNone(check(answer))

    def test_missing_empty_and_counted_files(self):
        t = TESTS[7]
        _, _, problems = check_result(
            t,
            result(
                "done", [("report.md", "2.0 KB"), ("a.png", "1.0 KB"), ("charts/b.png", "3.0 KB"), ("c.png", "0 bytes")]
            ),
        )
        self.assertEqual(problems, ["out/sales_clean.csv: missing or empty", "out/*.png: 2 of 3 files"])
        _, _, problems = check_result(
            TESTS[8],
            result(
                "ok",
                [
                    ("sudoku.py", "5.0 KB"),
                    ("test_sudoku.py", "3.0 KB"),
                    ("examples/easy.txt", "90 bytes"),
                    ("examples/hard.txt", "90 bytes"),
                    ("examples/evil.txt", "90 bytes"),
                ],
            ),
        )
        self.assertEqual(problems, [])

    def test_no_answer_and_wrong_figure(self):
        _, _, problems = check_result(TESTS[9], result("", [], head="Task t-1 · claude · message 1 · exit code 1"))
        self.assertIn("the agent did not answer: exit code 1", problems)
        _, _, problems = check_result(
            TESTS[3], result("The payment is 1,023.40 a month.", [("mortgage.xlsx", "30.0 KB")])
        )
        self.assertEqual(len(problems), 1)
        _, _, problems = check_result(
            TESTS[3], result("Rata 990,55 €, interessi 97.164 €.", [("mortgage.xlsx", "30.0 KB")])
        )
        self.assertEqual(problems, [])

    def test_finished_task_result(self):
        session = Mock(id="fixed-session")
        tool_result = (
            result(
                "The roots are −1,8793852416, 0,3472963553 and 1,5320888862.",
                [("plot.png", "44.1 KB"), ("solution.md", "2.2 KB")],
            ),
            0,
            False,
        )
        remote = Mock()
        with (
            patch("sandboxctl.testing.results.open_session", return_value=session),
            patch("sandboxctl.testing.results.start_session"),
            patch("sandboxctl.testing.results.call_tool", return_value=tool_result),
            patch("sandboxctl.testing.results.close_session") as close,
        ):
            completed = run_test(remote, TESTS[0], "claude", None, desktop=True, timeout_s=60)
        self.assertIs(completed.status, ResultStatus.OK)
        self.assertEqual(completed.task, "t-20261202-150345-2b97")
        self.assertEqual(completed.session, "fixed-session")
        self.assertEqual(completed.problems, [])
        self.assertEqual(completed.files, [("plot.png", "44.1 KB"), ("solution.md", "2.2 KB")])
        self.assertIn("~$0.12", completed.head)
        self.assertTrue(completed.answer.startswith("The roots"))
        close.assert_called_once_with(session)

    def test_preflight_waits_for_recording_to_be_alive(self):
        from sandboxctl.testing.preflight import preflight

        remote = Mock(base="https://fixture.invalid")
        session = Mock()
        status = '{"recording": {"alive": null}}'
        marker = "sandboxctl-test-123"
        module = "sandboxctl.testing.preflight"
        with (
            patch(f"{module}.remote_get", side_effect=[(200, ""), (401, ""), (200, status), (200, marker)]),
            patch(f"{module}.open_session", return_value=session),
            patch(f"{module}.start_session", return_value={"serverInfo": {"name": "fixture"}}),
            patch(
                f"{module}.post",
                return_value={"tools": [{"name": name} for name in ("shell", "files", "task", "screenshot")]},
            ),
            patch(f"{module}.call_tool", side_effect=[(marker, 0, False), ("", 1, False)]),
            patch(f"{module}.recording", side_effect=[{"alive": False}, {"alive": True}]) as recording,
            patch(f"{module}.close_session") as close,
            patch(f"{module}.time.sleep"),
            patch(f"{module}.time.time", return_value=123),
        ):
            self.assertEqual(preflight(remote), (True, 0))
        self.assertEqual(recording.call_count, 2)
        close.assert_called_once_with(session)

    def test_the_versions_of_an_image(self):
        pick = pick_image
        self.assertEqual(pick("tomp32/agent-sandbox:cpu"), "tomp32/agent-sandbox:cpu")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu", cuda=True), "tomp32/agent-sandbox:cuda")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu", headless=True), "tomp32/agent-sandbox:cpu-headless")
        self.assertEqual(
            pick("tomp32/agent-sandbox:cpu", cuda=True, headless=True), "tomp32/agent-sandbox:cuda-headless"
        )
        self.assertEqual(pick("tomp32/agent-sandbox:cuda", headless=True), "tomp32/agent-sandbox:cuda-headless")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu-headless", cuda=True), "tomp32/agent-sandbox:cuda-headless")
        self.assertEqual(pick("registry.example.org:5000/box:1", cuda=True), "registry.example.org:5000/box:1-cuda")
        self.assertEqual(pick("agent-sandbox", headless=True), "agent-sandbox:headless")
        self.assertEqual(pick("tomp32/agent-sandbox:1.4.0-cpu", cuda=True), "tomp32/agent-sandbox:1.4.0-cuda")
        self.assertEqual(
            pick("tomp32/agent-sandbox:1.4.0-cpu", cuda=True, headless=True), "tomp32/agent-sandbox:1.4.0-cuda-headless"
        )
        self.assertEqual(
            pick("tomp32/agent-sandbox:1.4.0-cuda", headless=True), "tomp32/agent-sandbox:1.4.0-cuda-headless"
        )

    def test_one_version_for_the_tool_and_the_images(self):
        import sys

        sys.path.insert(0, str(ROOT))
        from pcctl import __version__

        self.assertEqual(VERSION, __version__)
        self.assertEqual(PUBLIC_IMAGE, f"tomp32/agent-sandbox:{__version__}-cpu")

    def test_sales_file_is_always_the_same(self):
        a, b = sales_csv(), sales_csv()
        self.assertEqual(a, b)
        self.assertEqual(a.splitlines()[0], "date,category,quantity,unit_price")
        self.assertGreater(len(a.splitlines()), 1400)


class TestImageTags(unittest.TestCase):
    def test_variant_tags(self):
        for tag, expected in (
            ("box", ("box", "box:cuda", "box:headless", "box:cuda-headless")),
            ("box:cpu", ("box:cpu", "box:cuda", "box:cpu-headless", "box:cuda-headless")),
            ("box:1", ("box:1", "box:1-cuda", "box:1-headless", "box:1-cuda-headless")),
            (
                "registry.example.org:5000/box",
                (
                    "registry.example.org:5000/box",
                    "registry.example.org:5000/box:cuda",
                    "registry.example.org:5000/box:headless",
                    "registry.example.org:5000/box:cuda-headless",
                ),
            ),
        ):
            self.assertEqual(
                tuple(variant_tag(tag, kind, desktop=desktop) for desktop in (True, False) for kind in ImageKind),
                expected,
            )


class TestDeployment(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.deployment = Deployment(Path(self.tmp.name))
        self.path = self.deployment.path

    def test_login_none_clears_only_selected_credentials(self) -> None:
        from sandboxctl.accounts import cmd_login
        from sandboxctl.options import LoginOptions
        from sandboxctl.deployment import edit_accounts, read_accounts

        (self.path / ".env").write_text("CLAUDE_LOGIN=subscription\nCODEX_LOGIN=api-key\n")
        edit_accounts(
            self.deployment,
            {
                "ANTHROPIC_API_KEY": "fixture-claude",
                "CLAUDE_CODE_OAUTH_TOKEN": "fixture-token",
                "OPENAI_API_KEY": "fixture-codex",
                "CODEX_AUTH_JSON": "fixture-auth",
            },
        )
        with patch("sandboxctl.accounts.apply_accounts"):
            cmd_login(Configuration({}), LoginOptions(dir=str(self.path), agent="claude", method="none", status=False))
            self.assertEqual(
                read_accounts(self.deployment),
                {
                    "ANTHROPIC_API_KEY": "",
                    "CLAUDE_CODE_OAUTH_TOKEN": "",
                    "OPENAI_API_KEY": "fixture-codex",
                    "CODEX_AUTH_JSON": "fixture-auth",
                },
            )
            cmd_login(Configuration({}), LoginOptions(dir=str(self.path), agent="codex", method="none", status=False))
        self.assertEqual(read_accounts(self.deployment)["OPENAI_API_KEY"], "")
        self.assertEqual(read_accounts(self.deployment)["CODEX_AUTH_JSON"], "")
        self.assertEqual(read_env(self.deployment), {"CLAUDE_LOGIN": "none", "CODEX_LOGIN": "none"})

    def test_key_sync_rejects_malformed_file_and_name(self) -> None:
        from sandboxctl.common import CliError
        from sandboxctl.keys import cmd_key
        from sandboxctl.options import KeyOptions

        (self.path / ".env").touch()
        path = keys_path(self.deployment)
        path.parent.mkdir()
        config = Configuration({"SANDBOX_API_KEY": "a" * 24})
        args = KeyOptions(dir=str(self.path), action="sync", name="admin")
        with patch("sandboxctl.keys.reload_proxy") as reload:
            for malformed in ("no-separator", "bad name:" + "b" * 24, "valid:short"):
                with self.subTest(malformed=malformed):
                    path.write_text(malformed + "\n")
                    with self.assertRaises(CliError):
                        cmd_key(config, args)
                    self.assertEqual(path.read_text(), malformed + "\n")
                    self.assertFalse((self.path / "nginx").exists())
            path.write_text("valid:" + "b" * 24 + "\n")
            args.name = "bad name"
            with self.assertRaises(CliError):
                cmd_key(config, args)
            path.write_bytes(b"bad\xff")
            args.name = "admin"
            with self.assertRaises(CliError):
                cmd_key(config, args)
            self.assertEqual(path.read_bytes(), b"bad\xff")
            reload.assert_not_called()
            path.write_text("valid:" + "b" * 24 + "\n")
            self.assertEqual(cmd_key(config, args), 0)
            self.assertEqual(
                read_keys(self.deployment), {"admin": ApiKey("admin", "a" * 24), "valid": ApiKey("valid", "b" * 24)}
            )
            reload.assert_called_once()

    def test_env_editing(self):
        env = self.path / ".env"
        env.write_text("# comment\n X = old\nY=unchanged=too\n#X=commented\n")
        edit_env(self.deployment, {"X": "new", "Z": "added"})
        self.assertEqual(env.read_text(), "# comment\nX=new\nY=unchanged=too\n#X=commented\nZ=added\n")
        self.assertEqual(read_env(self.deployment), {"X": "new", "Y": "unchanged=too", "Z": "added"})
        self.assertEqual(stat.S_IMODE(env.stat().st_mode), 0o644)

    def test_three_views_of_keys(self):
        keys = {name: ApiKey(name, value) for name, value in (("z", "synthetic_z"), ("a", "synthetic_a"))}
        write_keys(self.deployment, keys)
        self.assertEqual(read_keys(self.deployment), keys)
        self.assertEqual(
            keys_path(self.deployment).read_text(),
            "# name:key, managed by `sandboxctl key`. These keys open the sandbox: keep them private.\na:synthetic_a\nz:synthetic_z\n",
        )
        self.assertEqual(
            (self.path / "nginx/keys/api_keys.map").read_text(),
            '# Written by sandboxctl: do not edit.\n"synthetic_a" "a";\n"synthetic_z" "z";\n',
        )
        self.assertEqual(
            (self.path / "secrets/gateway/api_keys").read_text(),
            "# Written by sandboxctl: do not edit.\n"
            + "".join(
                f"{name}:sha256:{hashlib.sha256(keys[name].value.encode()).hexdigest()}\n" for name in sorted(keys)
            ),
        )
        for path, mode in (
            ("secrets/api_keys", 0o600),
            ("nginx/keys/api_keys.map", 0o600),
            ("secrets/gateway/api_keys", 0o644),
        ):
            self.assertEqual(stat.S_IMODE((self.path / path).stat().st_mode), mode)
        launcher_token(self.deployment)
        token = self.path / "secrets/launcher/token"
        before = token.read_bytes()
        launcher_token(self.deployment)
        self.assertEqual(token.read_bytes(), before)

    def test_worker_limits(self):
        for gb, expected in (
            (1, ("2g", "1")),
            (8, ("4g", "3")),
            (16, ("8g", "3")),
            (23, ("8g", "3")),
            (24, None),
            (64, None),
            (None, None),
        ):
            with self.subTest(gb=gb), patch.dict(os.environ, {"SANDBOX_DOCKER": "/bin/false"}):
                with patch(
                    "sandboxctl.engine.run",
                    return_value=subprocess.CompletedProcess([], 0, str(gb * 2**30) if gb else "", ""),
                ):
                    want = (
                        {}
                        if expected is None
                        else {
                            "SANDBOX_WORKER_MEMORY": expected[0],
                            "SANDBOX_MAX_WORKERS": expected[1],
                            "SANDBOX_MAX_SESSIONS": expected[1],
                        }
                    )
                    self.assertEqual(worker_limits(Configuration.from_env()), want)

    def test_rendering_against_old_implementation(self):
        fake = self.path / "engine"
        fake.write_text('#!/bin/sh\ncase "$*" in info) echo nvidia.com/gpu=all;; *) exit 1;; esac\n')
        fake.chmod(0o755)
        for case, flags in (
            ("public", []),
            ("local", ["--local", "--https-port", "9443", "--http-port", "9080"]),
            ("cuda", ["--cuda", "--headless"]),
            ("gpu", ["--gpu"]),
            ("cdi", ["--gpu"]),
        ):
            with self.subTest(case=case):
                target = self.path / case
                env = dict(
                    os.environ,
                    SANDBOX_DOCKER=str(fake) if case == "cdi" else "/bin/false",
                    SANDBOX_API_KEY="sbx_fixture_12345678901234567890",
                )
                subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "sandbox/sandboxctl"),
                        "init",
                        str(target),
                        "--name",
                        "fixture",
                        "--tz",
                        "UTC",
                        "--domain",
                        "example.org",
                        "--email",
                        "a@example.org",
                        "--claude",
                        "none",
                        "--codex",
                        "none",
                        "--no-start",
                        *flags,
                    ],
                    env=env,
                    check=True,
                    capture_output=True,
                )
                golden = ROOT / "tests/golden" / case
                for expected in golden.rglob("*"):
                    if expected.is_file():
                        self.assertEqual(
                            (target / expected.relative_to(golden)).read_bytes(),
                            expected.read_bytes(),
                            str(expected.relative_to(golden)),
                        )


class TestZipapp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = ROOT / "dist/sandboxctl"
        if not cls.archive.is_file():
            subprocess.run(["make", "sandboxctl"], cwd=ROOT, check=True)

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(self.archive), *args],
            env=dict(os.environ, SANDBOX_DOCKER="/bin/false", SANDBOX_API_KEY="sbx_fixture_12345678901234567890"),
            capture_output=True,
            text=True,
        )

    def test_version(self):
        result = self.run_cli("--version")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, f"sandboxctl {VERSION}\n", ""))

    def test_list(self):
        result = self.run_cli("test", "--list")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(result.stdout.splitlines()), 11)
        for job in TESTS:
            self.assertIn(job.name, result.stdout)

    def test_init(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "fixture"
            result = self.run_cli(
                "init",
                str(target),
                "--domain",
                "example.org",
                "--email",
                "a@example.org",
                "--tz",
                "UTC",
                "--claude",
                "none",
                "--codex",
                "none",
                "--no-start",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            golden = ROOT / "tests/golden/public"
            for expected in golden.rglob("*"):
                if expected.is_file():
                    self.assertEqual((target / expected.relative_to(golden)).read_bytes(), expected.read_bytes())

    def test_checkout_required(self):
        for cmd in ("build", "snapshot"):
            result = self.run_cli(cmd)
            self.assertEqual(
                (result.returncode, result.stderr), (1, "sandboxctl: this command needs a repository checkout.\n")
            )


if __name__ == "__main__":
    unittest.main()


class ProxyCertificateRepairTest(unittest.TestCase):
    LOG = (
        'proxy-1  | nginx: [emerg] SSL_CTX_use_PrivateKey("/etc/letsencrypt/live/sbx/privkey.pem") failed '
        "(SSL: error:05800074:x509 certificate routines::key values mismatch)\n"
    )

    def run_repair(self, local_ca, state="restarting"):
        from sandboxctl import lifecycle

        calls = []

        def fake_compose(configuration, d, *args, **kwargs):
            calls.append(args)
            stdout = state if args[0] == "ps" else self.LOG if args[0] == "logs" else ""
            return subprocess.CompletedProcess(args, 0, stdout, "")

        with tempfile.TemporaryDirectory() as d:
            Path(d, ".env").write_text(f"USE_LOCAL_CA={1 if local_ca else 0}\n")
            with patch.object(lifecycle, "compose", fake_compose), patch.object(lifecycle.time, "sleep"):
                lifecycle.repair_proxy_certificate(Configuration({}), Path(d))
        return calls

    def test_local_ca_certificate_is_made_again(self):
        calls = self.run_repair(local_ca=True)
        self.assertIn(("stop", "proxy"), calls)
        self.assertIn(
            ("run", "--rm", "--no-deps", "--entrypoint", "rm", "proxy", "-rf", "/etc/letsencrypt/live/sbx"), calls
        )
        self.assertEqual(calls[-1], ("up", "-d", "proxy"))

    def test_lets_encrypt_certificate_is_left_alone(self):
        calls = self.run_repair(local_ca=False)
        self.assertFalse([c for c in calls if c[0] in ("stop", "run", "up")])

    def test_running_proxy_is_left_alone(self):
        calls = self.run_repair(local_ca=True, state="running")
        self.assertFalse([c for c in calls if c[0] in ("logs", "stop", "run", "up")])


class OwnershipMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name)
        (self.d / ".env").write_text("SANDBOX_NAME=fixture\nSANDBOX_IMAGE=fixture:cpu\n")
        (self.d / "compose.yaml").write_text("tmpfs:\n  - /run/user/1000:uid=1000,gid=1000,mode=0700\n")
        for folder in ("records", "sessions", "test-results"):
            (self.d / folder).mkdir()
        self.configuration = Configuration({})

    def fake_compose(self, owners, chown_result=0):
        calls = []

        def compose(configuration, directory, *args, **kwargs):
            self.assertEqual(directory, self.d)
            calls.append(args)
            if kwargs.get("interactive_io"):
                return chown_result
            return subprocess.CompletedProcess(args, 0, "\n".join(owners) + "\n", "")

        return compose, calls

    def test_migration_checks_tops_and_changes_only_mismatched_trees(self):
        from sandboxctl import ownership

        compose, calls = self.fake_compose(
            ["10001:10001", "1000:1000", "10001:10001", "1000:1000", "10001:10001", "1000:1000", "10001:1000"]
        )
        with patch.object(ownership, "compose", compose), patch.object(ownership, "out") as out:
            ownership.migrate_ownership(
                ownership.check_ownership(self.configuration, self.d), self.configuration, self.d
            )
        prefix = (
            "run",
            "--rm",
            "--no-deps",
            "-T",
            "--user",
            "root",
            "--volume",
            "fixture_workers:/workers",
            "--volume",
            f"{self.d}/records:/ownership/records",
            "--volume",
            f"{self.d}/sessions:/ownership/sessions",
            "--volume",
            f"{self.d}/test-results:/ownership/test-results",
        )
        self.assertEqual(calls[0][: len(prefix)], prefix)
        self.assertEqual(
            calls[0][-6:],
            (
                "/home/agent",
                "/home/agent/work/tasks",
                "/workers",
                "/ownership/records",
                "/ownership/sessions",
                "/ownership/test-results",
            ),
        )
        self.assertEqual(
            calls[1],
            prefix
            + (
                "--entrypoint",
                "chown",
                "sandbox",
                "-hR",
                "10001:10001",
                "/home/agent",
                "/workers",
                "/ownership/sessions",
                "/ownership/test-results",
            ),
        )
        out.assert_called_once()
        self.assertIn("/run/user/10001:uid=10001,gid=10001", (self.d / "compose.yaml").read_text())

    def test_matching_owners_do_not_trigger_chown(self):
        from sandboxctl import ownership

        (self.d / "test-results").rmdir()
        for owner in ("10001:10001", "1000:1000"):
            with self.subTest(owner=owner):
                compose, calls = self.fake_compose([owner] * 6)
                with patch.object(ownership, "compose", compose), patch.object(ownership, "out") as out:
                    ownership.migrate_ownership(
                        ownership.check_ownership(self.configuration, self.d), self.configuration, self.d
                    )
                self.assertEqual(len(calls), 1)
                self.assertNotIn("/ownership/test-results", calls[0])
                out.assert_not_called()
                uid = owner.split(":")[0]
                self.assertIn(f"/run/user/{uid}:uid={uid},gid={uid}", (self.d / "compose.yaml").read_text())

    def test_failed_chown_stops_before_up(self):
        from sandboxctl import lifecycle, ownership
        from sandboxctl.common import CliError

        compose, calls = self.fake_compose(["10001:10001"] + ["1000:1000"] * 6, chown_result=1)
        with (
            patch.object(ownership, "compose", compose),
            patch.object(lifecycle, "compose") as up,
            patch.object(lifecycle, "stop_old_identity"),
        ):
            with self.assertRaisesRegex(CliError, "cannot change sandbox file ownership"):
                lifecycle.start(self.configuration, self.d)
        up.assert_not_called()
        self.assertEqual(len(calls), 2)
        self.assertIn("/run/user/1000:", (self.d / "compose.yaml").read_text())

    def test_upgrade_migrates_before_up(self):
        from sandboxctl import lifecycle, ownership
        from sandboxctl.options import UpgradeOptions

        calls = []

        def fake_compose(configuration, directory, *args, **kwargs):
            calls.append(args)
            if args[0] == "run" and "--entrypoint" in args and "sh" in args:
                self.assertIn("SANDBOX_IMAGE=new:cpu", (directory / ".env").read_text())
                return subprocess.CompletedProcess(args, 0, "10001:10001\n" + "1000:1000\n" * 6, "")
            if kwargs.get("interactive_io"):
                return 0
            return subprocess.CompletedProcess(args, 0, "sandbox healthy", "")

        with (
            patch.object(ownership, "compose", fake_compose),
            patch.object(lifecycle, "compose", fake_compose),
            patch.object(lifecycle, "discover_engine"),
            patch.object(lifecycle, "engine_call", return_value=0),
            patch.object(lifecycle, "worker_containers", return_value=[]),
            patch.object(lifecycle, "repair_proxy_certificate"),
        ):
            self.assertEqual(
                lifecycle.cmd_upgrade(self.configuration, UpgradeOptions(dir=str(self.d), image="new:cpu")), 0
            )
        self.assertEqual([call[0] for call in calls], ["run", "stop", "run", "up", "ps"])
        self.assertEqual(calls[1], ("stop", "sandbox", "monitor", "launcher"))
        self.assertIn("chown", calls[2])
        self.assertIn("/run/user/10001:", (self.d / "compose.yaml").read_text())

    def test_remove_uses_image_only_if_normal_removal_fails(self):
        from sandboxctl import lifecycle, ownership
        from sandboxctl.options import RemoveOptions

        args = RemoveOptions(dir=str(self.d), yes=True)
        for blocked in (False, True):
            with (
                self.subTest(blocked=blocked),
                patch.object(lifecycle, "worker_containers", return_value=[]),
                patch.object(lifecycle, "compose", return_value=0) as compose,
                patch.object(lifecycle, "discover_engine"),
                patch.object(lifecycle, "engine_capture", return_value=subprocess.CompletedProcess([], 0, "", "")),
                patch.object(ownership, "discover_engine"),
                patch.object(ownership, "engine_call", return_value=0) as call,
                patch.object(
                    ownership.shutil, "rmtree", side_effect=[PermissionError(), None] if blocked else [None]
                ) as remove,
            ):
                self.assertEqual(lifecycle.cmd_remove(self.configuration, args), 0)
                compose.assert_called_once_with(
                    self.configuration, self.d, "down", "-v", "--remove-orphans", interactive_io=True
                )
                self.assertEqual(remove.call_count, 2 if blocked else 1)
                if blocked:
                    self.assertEqual(
                        call.call_args.args[1:],
                        (
                            "run",
                            "--rm",
                            "--user",
                            "root",
                            "--entrypoint",
                            "find",
                            "--volume",
                            f"{self.d}:/deployment",
                            "fixture:cpu",
                            "/deployment",
                            "-mindepth",
                            "1",
                            "-delete",
                        ),
                    )
                else:
                    call.assert_not_called()

    def test_init_chowns_output_directories_to_new_uid_when_root(self):
        from sandboxctl.cli import main

        target = self.d / "new"
        with (
            patch.dict(os.environ, {"SANDBOX_DOCKER": "/bin/false"}),
            patch("sandboxctl.init.os.getuid", return_value=0),
            patch("sandboxctl.init.os.chown") as chown,
        ):
            self.assertEqual(
                main(
                    [
                        "init",
                        str(target),
                        "--domain",
                        "example.org",
                        "--email",
                        "a@example.org",
                        "--claude",
                        "none",
                        "--codex",
                        "none",
                        "--no-start",
                    ]
                ),
                0,
            )
        self.assertEqual(
            [call.args for call in chown.call_args_list],
            [(target / "records", 10001, 10001), (target / "sessions", 10001, 10001)],
        )
        self.assertIn("/run/user/10001:uid=10001,gid=10001", (target / "compose.yaml").read_text())
