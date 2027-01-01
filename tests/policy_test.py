"""Exercise negative cases so the publication guard cannot silently become a no-op."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import package  # noqa: E402
import policy  # noqa: E402


class PolicyTests(unittest.TestCase):
    def test_only_read_only_hosted_jobs(self):
        workflow = (policy.ROOT / policy.WORKFLOW).read_text()
        policy.check_workflow(workflow)
        for change in (
            ("ubuntu-24.04-arm", "local-pool"),
            ("ubuntu-24.04", "self-hosted"),
            ("contents: read", "contents: write"),
            ("persist-credentials: false", "persist-credentials: true"),
            ("github.event.pull_request.head.sha", "github.event.pull_request.base.sha"),
            ("fetch-depth: 0", "fetch-depth: 1"),
            ("actions/checkout@", "actions/checkout@v"),
            ("make ci", "make build"),
            ("pull_request:", "pull_request_target:"),
            ("always()", "success()"),
            ("test ", "echo "),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                policy.check_workflow(workflow.replace(*change))

    def test_paths_permissions_and_blobs(self):
        for path, mode, data in (
            ("agent.token", "100644", b"hidden"),
            ("src/config.blood", "120000", b"elsewhere"),
            ("src/tool.blood", "100755", b"binary"),
            ("src/main.blood", "100644", b"\0"),
            ("examples/home.local.json", "100644", b"{}"),
            (".github/workflows/extra.yml", "100644", b"run: extra"),
            ("docs/notes.md", "100644", b" " * (512 * 1024 + 1)),
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                policy.check_tree([(mode, path, data)], current=False)

    def test_only_the_tested_bytes_and_modes_enter_release_archives(self):
        expected = {"platform/crowdci": (0o755, b"exe"), "platform/notices/LICENSE": (0o644, b"notice")}
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "one", Path(tmp) / "two"
            for path in (first, second):
                package.write_archive(path, expected)
                package.verify_archive(path, expected)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            for wrong in (
                {**expected, "additional": (0o600, b"secret")},
                {**expected, "platform/crowdci": (0o755, b"alt")},
                {**expected, "platform/crowdci": (0o644, b"exe")},
                {"platform/crowdci": expected["platform/crowdci"]},
            ):
                with self.assertRaises(ValueError):
                    package.verify_archive(first, wrong)
            second.write_bytes(first.read_bytes()[:-3])
            with self.assertRaises(EOFError):
                package.verify_archive(second, expected)

    def test_metadata_and_personal_details(self):
        policy.check_identity("123+example@users.noreply.github.com")
        with self.assertRaises(ValueError):
            policy.check_identity("example@example.org")
        for value in ("/Users/" + "sample/Code", "/home/" + "someone/repo", "192." + "168.0.1",
                      "a@" + "gmail.com", "-----BEGIN " + "PRIVATE KEY-----",
                      "admin." + "home.arpa", "\u202e"):
            with self.assertRaises(ValueError):
                policy.check_text(value.encode())


if __name__ == "__main__":
    unittest.main(verbosity=2)
