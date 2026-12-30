"""Guarded adapters for personal Windows CLIs. No key input, no billing API."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .safety import (BASE, MAX_INPUT, MAX_OUTPUT, Problem, dumps, now, require,
                     scratch, strict_json)

TOOLS = ("codex", "claude")
BLOCK = {
    "codex": ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "CODEX_API_BASE_URL",
              "OPENAI_API_BASE", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID", "OPENAI_API_KEY_FILE",
              "AZURE_OPENAI_API_KEY", "AZURE_OPENAI_ENDPOINT", "CODEX_ACCESS_TOKEN",
              "OPENAI_ACCESS_TOKEN", "CODEX_REMOTE", "CODEX_HOME", "CODEX_MODEL_PROVIDER"),
    "claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
               "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX",
               "CLAUDE_CODE_USE_FOUNDRY", "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_USE_GATEWAY",
               "ANTHROPIC_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "CLAUDE_CONFIG_DIR",
               "CLAUDE_CODE_API_KEY_HELPER_TTL_MS", "CLAUDE_CODE_USE_ANTHROPIC_API",
               "CLAUDE_CODE_USE_CCR", "ANTHROPIC_FOUNDRY_API_KEY", "CLAUDE_CODE_SIMPLE")
}
SAFE_FEATURES = ("shell_tool", "unified_exec", "hooks", "plugins", "multi_agent_v2",
                 "memories", "code_mode", "code_mode_host")
REQUIRED = {
    "codex": ("--ephemeral", "--web-search", "--no-subagents", "--ignore-user-config",
              "--skip-git-repo-check", "--no-read-memories", "--sandbox", "--disable",
              "--output-schema", "--output-last-message"),
    "claude": ("--print", "--safe-mode", "--strict-mcp-config", "--no-chrome", "--restricted",
               "--no-session-persistence", "--output-format", "--json-schema", "--tools",
               "--permission-mode", "--model", "--disable-slash-commands", "--prompt-suggestions"),
}
PS = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
SIGN = r"""
$ErrorActionPreference = 'Stop'
Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Security\Microsoft.PowerShell.Security.psd1"
Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Utility\Microsoft.PowerShell.Utility.psd1"
Import-Module "$PSHOME\Modules\Microsoft.PowerShell.Management\Microsoft.PowerShell.Management.psd1"
$s = Get-AuthenticodeSignature -LiteralPath $env:MF_SIGNED_EXE
if ($s.Status -ne 'Valid') { exit 2 }
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
[pscustomobject]@{subject=$s.SignerCertificate.Subject; product=(Get-Item -LiteralPath $env:MF_SIGNED_EXE).VersionInfo.ProductName} | ConvertTo-Json -Compress
"""


def network_locked():
    return os.getenv("CODEX_SANDBOX_NETWORK_DISABLED", "").lower() in ("1", "true", "yes")


def overrides(tool):
    # Never copy/display a key or probe credential files.
    return any(k in os.environ for k in BLOCK[tool])


def failure(output):
    s = output.decode("utf-8", "replace").lower()
    categories = (
        ("usage_limit_reached", ("rate limit", "429", "quota", "usage limit", "limit reached", "한도")),
        ("billing_unverified", ("credit", "payment", "billing", "insufficient funds")),
        ("not_logged_in", ("not logged", "sign in", "401", "authentication", "please log in")),
        ("network_restricted", ("enotfound", "network", "dns", "could not connect",
                                "connection refused", "failed to connect", "econnreset", "proxy")),
        ("unsupported_cli", ("unknown option", "unexpected argument", "unknown feature")),
        ("permission_denied", ("os error 5", "access is denied", "permission denied", "액세스가 거부")),
        ("timeout", ("timed out", "timeout")),
    )
    return next((k for k, terms in categories if any(t in s for t in terms)), "cli_failed")


def run(args, directory, data=b"", timeout=20, env=None, output_path=None):
    """Drain both pipes concurrently, kill on overflow, avoid retaining diagnostic text."""
    require(len(data) <= MAX_INPUT, code="size_limit")
    try:
        p = subprocess.Popen([str(a) for a in args], cwd=directory, shell=False, env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise Problem("executable_not_found") from exc
    except PermissionError as exc:
        raise Problem("permission_denied", stage="execute") from exc
    except OSError as exc:
        raise Problem("cli_failed", stage="execute") from exc
    a, b = bytearray(), bytearray()
    overflow = threading.Event()

    def read(pipe, buf):
        with pipe:
            while block := pipe.read1(8192):
                if len(buf) + len(block) > MAX_OUTPUT:
                    overflow.set()
                    return
                buf.extend(block)

    def write():
        try:
            with p.stdin:
                p.stdin.write(data)
        except OSError:
            pass

    workers = [threading.Thread(target=read, args=(p.stdout, a), daemon=True),
               threading.Thread(target=read, args=(p.stderr, b), daemon=True),
               threading.Thread(target=write, daemon=True)]
    for t in workers:
        t.start()
    until = time.monotonic() + timeout
    try:
        while p.poll() is None:
            if time.monotonic() >= until:
                raise Problem("timeout")
            if overflow.wait(.04) or (output_path and output_path.exists()
                                      and output_path.stat().st_size > MAX_OUTPUT):
                raise Problem("size_limit")
    finally:
        if p.poll() is None:
            p.kill()
        p.wait()
        for t in workers:
            t.join(1)
    if overflow.is_set():
        raise Problem("size_limit")
    if any(t.is_alive() for t in workers):
        raise Problem("timeout")
    return p.returncode, bytes(a), bytes(b)


def checked(args, cwd, **kw):
    status, out, err = run(args, cwd, **kw)
    if status:
        raise Problem(failure(out + err))
    return out


def powershell(script, cwd, extra=None):
    return checked([PS, "-NoProfile", "-NonInteractive", "-Command", script], cwd,
                   env=dict(os.environ, **(extra or {})))


def signature(path, tool, cwd):
    try:
        info = strict_json(powershell(SIGN, cwd, {"MF_SIGNED_EXE": str(path)}))
    except Problem as e:
        if e.code in ("timeout", "permission_denied"):
            raise
        raise Problem("signature_invalid") from e
    publisher = (r'"OpenAI(?: OpCo)?, (?:LLC|Inc\.?)"|OpenAI' if tool == "codex"
                 else r'"Anthropic, PBC"|Anthropic PBC|Anthropic')
    valid = re.search(r'(?:^|,\s*)O=(?:' + publisher + r')(?:,|$)', info["subject"], re.I)
    require(valid, code="signature_invalid")
    product = info.get("product")
    if product:
        require(tool.casefold() in product.casefold(), code="signature_invalid")
    return product or ("Codex CLI" if tool == "codex" else "Claude Code")


def newest(root, pattern):
    def modified(path):
        try:
            return path.stat().st_mtime
        except OSError:
            return -1
    try:
        return sorted(root.glob(pattern), key=modified, reverse=True)
    except OSError:
        return []


def candidates(tool, cwd):
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
    exe = tool + ".exe"
    if tool == "codex":
        yield from newest(local / "OpenAI/Codex/bin", "*/codex.exe")
        yield local / "OpenAI/Codex/bin" / exe
        if os.getenv("CODEX_APP_RUNTIME_CLI_PATH"):
            yield Path(os.environ["CODEX_APP_RUNTIME_CLI_PATH"])
    else:
        yield from newest(local / "Claude-Data", "*/claude-code/*/*/claude.exe")
        yield from newest(local / "Claude-Data", "*/claude-code/*/claude.exe")
        yield home / ".local/bin" / exe
        yield from newest(home / ".vscode/extensions",
                          "anthropic.claude-code-*/resources/native-binary/claude.exe")
    if found := shutil.which(exe):
        yield Path(found)
    if tool == "codex":
        if os.getenv("CODEX_ELECTRON_RESOURCES_PATH"):
            yield Path(os.environ["CODEX_ELECTRON_RESOURCES_PATH"]) / exe
        if PS.is_file():
            try:
                result = powershell("(Get-AppxPackage -Name 'OpenAI.Codex' | Select-Object -First 1).InstallLocation", cwd)
                if result.strip():
                    yield Path(result.decode("utf8", "replace").strip()) / "app/resources/codex.exe"
            except Problem:
                pass


def locate(tool, cwd):
    require(tool in TOOLS)
    errors, seen = [], set()
    for item in candidates(tool, cwd):
        try:
            if not item.is_absolute() or item.name.lower() != tool + ".exe":
                continue
            path = item.resolve()
            if path in seen or not path.is_file() or path.name.lower() != tool + ".exe":
                continue
            seen.add(path)
            product = signature(path, tool, cwd)
            version = checked([path, "--version"], cwd).decode("utf8", "replace")
            match = re.search(r"\b\d+\.\d+\.\d+(?:[-.a-z0-9]+)?", version, re.I)
            if not match or tool not in version.lower():
                raise Problem("unsupported_cli")
            return path, product, match[0]
        except Problem as exc:
            errors.append(exc.code)
        except OSError:
            errors.append("permission_denied")
    raise Problem(errors[0] if errors else "executable_not_found", stage="locate")


def capabilities(tool, exe, cwd):
    help_text = checked([exe, "--help"], cwd)
    if tool == "codex":
        help_text += checked([exe, "exec", "--help"], cwd)
        available = checked([exe, "features", "list"], cwd).decode("utf-8", "replace")
        require(all(re.search(r"^" + key + r"\s+", available, re.M) for key in SAFE_FEATURES),
                code="unsupported_cli")
    else:
        require(b"--json" in checked([exe, "auth", "status", "--help"], cwd), code="unsupported_cli")
    require(all(opt.encode() in help_text for opt in REQUIRED[tool]), code="unsupported_cli")


def auth(tool, exe, cwd, normal=False):
    require(not overrides(tool), "API 또는 인증 우선 설정 가능성이 있어 차단했습니다.", "account_blocked")
    if tool == "codex":
        status, out, err = run([exe, "login", "status"], cwd)
        if b"api key" in (out + err).lower():
            raise Problem("account_blocked")
        if not status and re.search(rb"(?im)^Logged in using ChatGPT\s*$", out + b"\n" + err):
            return "chatgpt"
        code = failure(out + err)
        raise Problem("not_logged_in" if code == "cli_failed" else code)
    flags = [] if normal else ["--safe-mode", "--strict-mcp-config", "--restricted"]
    status, out, err = run([exe, *flags, "auth", "status", "--json"], cwd)
    if status and not out:
        raise Problem(failure(err))
    a = strict_json(out)
    require(isinstance(a, dict), code="invalid_json")
    require(a.get("loggedIn") is True, code="not_logged_in")
    require(not status and a.get("authMethod") == "claude.ai" and a.get("apiProvider") == "firstParty"
            and a.get("apiKeySource") in (None, "", "none") and a.get("subscriptionType") == "pro",
            code="account_blocked")
    return "claude.ai / firstParty / pro"


@dataclass(frozen=True)
class Permit:
    """Short, in-memory user attestation from the same official subscription screens."""
    tool: str
    project: str
    expires: float
    version: str

    def check(self, tool, project, version):
        require(self.tool == tool and self.project == project and self.version == version
                and time.monotonic() < self.expires, code="billing_unverified")


def probe(tool, root):
    row = dict(tool=tool, checkedAt=now(), modelRequests=0, auth="unverified", signature=False,
               billing="unverified", creditChange="unverified", networkRestricted=network_locked(),
               overrideDetected=overrides(tool), scratch={}, blockers=[])
    start = time.monotonic()
    try:
        with scratch(root, row["scratch"]) as cwd:
            path, product, version = locate(tool, cwd)
            row.update(product=product, signature=True, version=version,
                       location=("user" if "windowsapps" not in str(path).lower() else "app"))
            capabilities(tool, path, cwd)
            row["optionsVerified"] = True
            row["auth"] = auth(tool, path, cwd)
            if tool == "claude":
                row["normalMatches"] = auth(tool, path, cwd, normal=True) == row["auth"]
                require(row["normalMatches"], code="account_blocked")
            row["personalPlan"] = "pro" if tool == "claude" else "unverified"
            row["status"] = "preflight_only"
    except Problem as exc:
        row.update(status=exc.code, stage=exc.stage)
        row["blockers"].append(exc.code)
    except OSError:
        row.update(status="permission_denied", stage="filesystem")
        row["blockers"].append("permission_denied")
    if network_locked():
        row["blockers"].append("network_restricted")
    row["blockers"].append("billing_unverified")
    row["durationMs"] = round((time.monotonic() - start) * 1000)
    return row


def command(tool, path, cwd, schema):
    if tool == "codex":
        schema_path = cwd / "schema.json"
        with schema_path.open("x", encoding="utf-8") as f:
            f.write(dumps(schema))
        feature_options = [s for key in SAFE_FEATURES for s in ("--disable", key)]
        return [path, "exec", "--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check",
                "--ignore-user-config", "--no-subagents", "--no-read-memories", "--web-search",
                "disabled", *feature_options, "--output-schema", schema_path,
                "--output-last-message", cwd / "result.json", "-"]
    return [path, "--print", "--safe-mode", "--restricted", "--strict-mcp-config", "--no-chrome",
            "--no-session-persistence", "--permission-mode", "dontAsk", "--disable-slash-commands",
            "--prompt-suggestions", "false", "--tools", "", "--model", "sonnet",
            "--output-format", "json", "--json-schema", json.dumps(schema)]


def parse_response(tool, status, out, err, cwd):
    if status:
        raise Problem(failure(out + err))
    if tool == "codex":
        f = cwd / "result.json"
        require(f.is_file() and not f.is_symlink() and f.resolve().parent == cwd.resolve(),
                code="invalid_json")
        require(f.stat().st_size <= MAX_OUTPUT, code="size_limit")
        return strict_json(f.read_bytes())
    obj = strict_json(out)
    require(isinstance(obj, dict), code="invalid_json")
    if obj.get("is_error") is not False or obj.get("subtype") != "success":
        raise Problem(failure(out + err))
    if isinstance(obj.get("structured_output"), dict):
        return obj["structured_output"]
    return strict_json(obj.get("result"))


def invoke(tool, project, root, permit, prompt, schema, started):
    """The only model boundary. Called from a fresh job, never during discovery."""
    require(tool in TOOLS)
    require(not network_locked(), code="network_restricted")
    require(isinstance(permit, Permit), code="billing_unverified")
    require(not overrides(tool), code="account_blocked")
    data = prompt.encode("utf-8")
    require(len(data) <= MAX_INPUT, code="size_limit")
    with scratch(root) as cwd:
        path, _, version = locate(tool, cwd)
        permit.check(tool, project, version)
        capabilities(tool, path, cwd)
        args = command(tool, path, cwd, schema)
        auth(tool, path, cwd)
        require(not network_locked(), code="network_restricted")
        require(not overrides(tool), code="account_blocked")
        permit.check(tool, project, version)
        started()
        status, out, err = run(args, cwd, data=data, timeout=120,
                               output_path=cwd / "result.json" if tool == "codex" else None)
        return parse_response(tool, status, out, err, cwd)
