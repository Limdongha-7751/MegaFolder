"""Offline only. No real account, usage page, AI executable or credential is needed."""
from copy import deepcopy
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch, Mock

import MegaFolder_Check as checker
from megafolder import cli
from megafolder.safety import (BASE, MAX_INPUT, MAX_OUTPUT, Problem, dumps, local_dir,
                               scratch, strict_json, uid)
from tests.common import FIX


class Adapter(unittest.TestCase):
    def setUp(self):
        self.root = BASE / "_local" / "tests" / uid()
        self.root.mkdir(parents=True)
        self.addCleanup(self.root.rmdir)

    def refuses(self, code, func, *args, **kwargs):
        with self.assertRaises(Problem) as err:
            func(*args, **kwargs)
        self.assertEqual(err.exception.code, code)

    def test_fresh_workspace_is_empty_and_cleaned(self):
        trace = {}
        with scratch(self.root, trace) as path:
            self.assertFalse(list(path.iterdir()))
            (path / "result.json").write_bytes(b"{}")
        self.assertEqual(trace, dict(create="ok", access="ok", cleanup="ok"))
        self.assertFalse(path.exists())
        with scratch(self.root) as second:
            self.assertNotEqual(path, second)

    def test_three_permission_stages(self):
        for op, stage in (("mkdir", "create"), ("open", "access"), ("rmdir", "cleanup")):
            trace = {}
            with self.subTest(stage=stage), patch.object(Path, op, side_effect=PermissionError()):
                with self.assertRaises(Problem) as caught:
                    with scratch(self.root, trace):
                        pass
                self.assertEqual(caught.exception.stage, stage)
                self.assertEqual(trace[stage], "permission_denied")
            for child in self.root.iterdir():
                self.assertEqual(child.parent, self.root)
                child.rmdir()

    def test_no_unknown_file_cleanup(self):
        with self.assertRaises(Problem) as e:
            with scratch(self.root) as work:
                unexpected = work / "keep.txt"
                unexpected.write_bytes(b"keep")
        self.assertEqual(e.exception.stage, "cleanup")
        self.assertEqual(unexpected.read_bytes(), b"keep")
        unexpected.unlink()
        work.rmdir()

    def test_refuses_sync_storage_before_creating_anything(self):
        self.refuses("unsafe_path", local_dir, self.root / "OneDrive - Example" / "sample")

    def test_locate_uses_user_copy_before_fallback(self):
        for tool, part in (("codex", "OpenAI/Codex/bin/revision/codex.exe"),
                           ("claude", "Claude-Data/synthetic/claude-code/9.3.5/build/claude.exe")):
            f = self.root / part
            f.parent.mkdir(parents=True)
            f.write_bytes(b"")
            try:
                with patch.dict(cli.os.environ, {"LOCALAPPDATA": str(self.root)}), \
                        patch.object(cli, "signature", return_value=tool), \
                        patch.object(cli, "checked", return_value=f"{tool} 9.3.5".encode()):
                    self.assertEqual(cli.locate(tool, self.root), (f, tool, "9.3.5"))
            finally:
                f.unlink()
                for parent in f.parents:
                    if parent == self.root:
                        break
                    parent.rmdir()

    def test_missing_binary_and_no_probing_unsigned_cli(self):
        with patch.object(cli, "candidates", return_value=[]):
            self.refuses("executable_not_found", cli.locate, "codex", self.root)
        with patch.object(cli, "powershell", side_effect=Problem("cli_failed")):
            self.refuses("signature_invalid", cli.signature, "test.exe", "codex", self.root)
        for name in ("OpenAIFake", "Other", "OpenAI Service", "Anthropic Other"):
            with patch.object(cli, "powershell", return_value=dumps({"subject": "CN=User, O="+name, "product": "codex"})):
                self.refuses("signature_invalid", cli.signature, "test.exe", "codex", self.root)
        with patch.object(cli, "powershell", return_value=dumps({"subject": 'O="OpenAI, LLC"', "product": "Other"})):
            self.refuses("signature_invalid", cli.signature, "test.exe", "codex", self.root)

    def test_missing_protection_options(self):
        with patch.object(cli, "checked", return_value=b"--help --json"):
            for tool in cli.TOOLS:
                self.refuses("unsupported_cli", cli.capabilities, tool, "placeholder", self.root)

    def test_override_blocks_login_probe_before_process(self):
        with patch.object(cli, "run") as run:
            for tool in cli.TOOLS:
                for key in cli.BLOCK[tool]:
                    with patch.dict(cli.os.environ, {key: "presence-only"}):
                        self.refuses("account_blocked", cli.auth, tool, "unused", self.root)
            run.assert_not_called()

    def test_codex_login_and_ambiguous_login(self):
        with patch.object(cli, "overrides", return_value=False), patch.object(cli, "run") as run:
            run.return_value = 0, b"", b"Logged in using ChatGPT\r\n"
            self.assertEqual(cli.auth("codex", "", self.root), "chatgpt")
            for answer in (b"Logged in using API Key", b"Logged in using ChatGPT\nAPI key selected"):
                run.return_value = 0, answer, b""
                self.refuses("account_blocked", cli.auth, "codex", "", self.root)
            run.return_value = 1, b"", b"Not logged in"
            self.refuses("not_logged_in", cli.auth, "codex", "", self.root)

    def test_claude_personal_pro_only(self):
        acc = dict(loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", subscriptionType="pro")
        with patch.object(cli, "overrides", return_value=False), patch.object(cli, "run") as run:
            run.return_value = 0, dumps(acc).encode(), b""
            self.assertIn("pro", cli.auth("claude", "", self.root))
            self.assertIn("--safe-mode", run.call_args.args[0])
            for difference in (dict(apiProvider="bedrock"), dict(authMethod="apiKey"), dict(subscriptionType="team"),
                               dict(subscriptionType="enterprise"), dict(subscriptionType=None), dict(apiKeySource="env")):
                run.return_value = 0, dumps({**acc, **difference}).encode(), b""
                self.refuses("account_blocked", cli.auth, "claude", "", self.root)
            run.return_value = 1, dumps({"loggedIn": False}).encode(), b""
            self.refuses("not_logged_in", cli.auth, "claude", "", self.root)

    def test_error_categories(self):
        for message, code in (("quota", "usage_limit_reached"), ("DNS", "network_restricted"),
                              ("credit", "billing_unverified"), ("401", "not_logged_in"),
                              ("os error 5", "permission_denied"), ("timed out", "timeout"),
                              ("unknown option", "unsupported_cli")):
            self.assertEqual(cli.failure(message.encode()), code)

    def test_local_process_stdin_preserves_metacharacters(self):
        # A fixed echo program. Test data is not executable, and never appears in argv.
        value = "한글 & | > $() %PATH%".encode()
        cmd = [sys.executable, "-I", "-c", "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())"]
        self.assertEqual(cli.run(cmd, self.root, value), (0, value, b""))

    def test_process_deadline_and_size_limits(self):
        self.refuses("timeout", cli.run, [sys.executable, "-I", "-c", "import time;time.sleep(2)"],
                     self.root, timeout=.06)
        self.refuses("size_limit", cli.run, [sys.executable, "-I", "-c", f"print('x'*{MAX_OUTPUT+2})"], self.root)
        with patch.object(cli.subprocess, "Popen") as process:
            self.refuses("size_limit", cli.run, [], self.root, b"z" * (MAX_INPUT+1))
            process.assert_not_called()

    def test_flags_and_empty_workspace(self):
        for tool in cli.TOOLS:
            with scratch(self.root) as cwd:
                args = cli.command(tool, "unused", cwd, dict(type="object"))
                self.assertIn("--no-session-persistence" if tool == "claude" else "--ephemeral", args)
                if tool == "codex":
                    self.assertIn("read-only", args)
                    self.assertEqual(args[-1], "-")
                    self.assertEqual([f.name for f in cwd.iterdir()], ["schema.json"])
                    self.assertNotIn("--json", args)
                else:
                    self.assertEqual(args[args.index("--tools")+1], "")
                    self.assertEqual(args[args.index("--model")+1], "sonnet")
                    self.assertFalse(list(cwd.iterdir()))

    def test_codex_uses_only_final_file(self):
        with scratch(self.root) as cwd:
            self.refuses("invalid_json", cli.parse_response, "codex", 0, b'{"event":"success"}', b"", cwd)
            p = cwd / "result.json"
            p.write_text('{"message":"ok"}', encoding="utf8")
            self.assertEqual(cli.parse_response("codex", 0, b"ignore", b"", cwd), {"message": "ok"})
            self.refuses("timeout", cli.parse_response, "codex", 1, b"{}", b"timeout", cwd)
            p.write_bytes(b" " * (MAX_OUTPUT + 1))
            self.refuses("size_limit", cli.parse_response, "codex", 0, b"", b"", cwd)

    def test_claude_json_both_routes_and_failure(self):
        meta = dict(subtype="success", is_error=False)
        def parse(**kw):
            return cli.parse_response("claude", 0, dumps({**meta, **kw}).encode(), b"", self.root)
        self.assertEqual(parse(structured_output={"x": 1}), dict(x=1))
        self.assertEqual(parse(result='{"x":1}'), dict(x=1))
        self.refuses("cli_failed", parse, is_error=True, result="{}")
        self.refuses("usage_limit_reached", parse, subtype="limit reached", result="{}")
        self.refuses("invalid_json", parse, result="not json")

    def test_permit_bound_to_project_version_and_time(self):
        p = cli.Permit("codex", "test", time.monotonic()+30, "v1")
        p.check("codex", "test", "v1")
        for args in (("codex", "other", "v1"), ("claude", "test", "v1"), ("codex", "test", "v2")):
            self.refuses("billing_unverified", p.check, *args)
        with patch.object(cli.time, "monotonic", return_value=p.expires):
            self.refuses("billing_unverified", p.check, "codex", "test", "v1")

    def test_restricted_cli_never_starts(self):
        with patch.object(cli, "network_locked", return_value=True), patch.object(cli, "run") as run:
            self.refuses("network_restricted", cli.invoke, "codex", "test", self.root, None, "", {}, Mock())
            run.assert_not_called()

    def test_checker_default_and_locked_test_no_request(self):
        fake = dict(status="preflight_only", networkRestricted=True, modelRequests=0)
        with patch.object(cli, "probe", side_effect=lambda *a: dict(fake)), patch.object(cli, "invoke") as call:
            for tool in cli.TOOLS:
                self.assertEqual(checker.check(tool, self.root), fake)
                self.assertEqual(checker.check(tool, self.root, True)["status"], "network_restricted")
            call.assert_not_called()

    def test_grader_accepts_positive_control_only_after_mock_response(self):
        gold = strict_json((FIX / "control.json").read_bytes())
        for tool in cli.TOOLS:
            with patch.object(cli, "invoke", return_value=gold) as fake:
                result = checker.smoke(tool, self.root, cli.Permit(tool, "smoke", 0, ""), Mock())
                self.assertEqual(result["quotes"], len(gold["rows"]))
                self.assertEqual(fake.call_args.args[4], (checker.VERIFY / "task.txt").read_bytes().decode("utf-8-sig"))
                self.assertEqual(fake.call_args.args[5], strict_json((checker.VERIFY / "answer.schema.json").read_bytes()))
                self.assertEqual(fake.call_count, 1)
        for fields in (dict(cue="unknown"), dict(seconds=True), dict(rows=gold["rows"][:-1]),
                       dict(rows=gold["rows"]*2)):
            self.refuses("evidence_validation_failed", checker.grade, {**gold, **fields})
        corrupt = deepcopy(gold)
        corrupt["rows"][0]["quote"] = "원문에 존재하지 않는 내용"
        self.refuses("evidence_validation_failed", checker.grade, corrupt)
