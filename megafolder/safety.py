"""Small fail-closed primitives. No credentials, remote URLs or shell hooks."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import secrets
import unicodedata
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath

BASE = Path(__file__).resolve().parents[1]
MAX_FILE = 256 * 1024
MAX_BATCH = 4 * 1024 * 1024
MAX_FILES = 100
MAX_INPUT = 160_000
MAX_OUTPUT = 700_000
SOURCES = ("ChatGPT", "Claude", "Gemini", "기타", "미상")
EXTENSIONS = {".txt", ".md", ".csv", ".json", ".py", ".spec"}

MESSAGES = {
    "duplicate_trial": "이미 독립 검증에서 요청한 입력입니다. AI 연결 관리에서 저장된 실험 기록을 확인하세요.",
    "studio_readonly": "촬영 모드에서는 저장된 검증 기록만 봅니다. 실제 연결 확인은 일반 실행에서 진행하세요.",
    "executable_not_found": "공식 사용자 설치 경로에서 CLI를 찾지 못했습니다.",
    "signature_invalid": "실행 파일의 유효한 공식 서명을 확인할 수 없습니다.",
    "permission_denied": "이 경로의 읽기·쓰기 또는 실행 권한이 없습니다.",
    "account_blocked": "개인 구독 여부 또는 인증 우선순위를 확인할 수 없습니다.",
    "not_logged_in": "공식 CLI의 개인 계정 로그인 상태를 확인하세요.",
    "network_restricted": "이 실행 환경에서는 외부 통신이 제한됩니다.",
    "billing_unverified": "포함량과 유료 사용 차단을 공식 화면에서 확인해야 합니다.",
    "usage_limit_reached": "포함 한도에 도달했습니다. 갱신 후 다시 확인하세요.",
    "invalid_json": "올바른 JSON 객체가 아닙니다.",
    "evidence_validation_failed": "파일 범위·버전·인용 또는 판정을 확인하세요.",
    "timeout": "허용된 실행 시간을 초과했습니다. 자동으로 재시도하지 않습니다.",
    "size_limit": "요청 또는 응답이 허용 크기를 넘었습니다.",
    "unsupported_cli": "필수 보호 옵션을 지원하는 공식 CLI가 필요합니다.",
    "cli_failed": "공식 CLI가 정상적인 결과를 반환하지 않았습니다.",
    "scope_required": "전송할 현재 프로젝트와 파일을 먼저 확인하세요.",
    "verification_required": "해당 제공자의 가상 자료 왕복 검증이 먼저 필요합니다.",
    "pending_review": "미해결 항목이 있습니다. 검토용 인계로 확인하세요.",
    "unsafe_path": "동기화 경로나 허용되지 않는 이름을 사용할 수 없습니다.",
    "bad_input": "입력 내용을 확인하세요.",
    "not_found": "해당 자료가 없습니다.",
    "stale": "자료가 변경되었습니다. 현재 버전을 다시 확인하세요.",
    "blocked_content": "민감정보 또는 문서 안의 명령이 의심되어 격리했습니다.",
    "interrupted": "이전 실행이 종료되었습니다. 범위를 확인하고 재개하세요.",
    "in_progress": "이 프로젝트에서 이미 분석 중입니다.",
}


class Problem(Exception):
    def __init__(self, code, detail="", stage=""):
        self.code, self.detail, self.stage = code, detail or MESSAGES.get(code, code), stage
        super().__init__(self.detail)

    def as_dict(self):
        return {"code": self.code, "message": self.detail, "stage": self.stage}


def require(condition, detail="", code="bad_input"):
    if not condition:
        raise Problem(code, detail)


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def uid():
    return secrets.token_hex(12)


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def strict_json(raw):
    def unique(items):
        result = {}
        for k, v in items:
            if k in result:
                raise Problem("invalid_json", "JSON에 중복 키가 있습니다.")
            result[k] = v
        return result

    def invalid(_):
        raise Problem("invalid_json")

    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8-sig")
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
        stack = [(value, 0)]
        while stack:
            node, depth = stack.pop()
            if depth > 64:
                raise Problem("invalid_json", "JSON 중첩은 64단계까지 허용합니다.")
            if type(node) in (list, dict):
                children = node.values() if isinstance(node, dict) else node
                stack.extend((v, depth + 1) for v in children if type(v) in (dict, list))
        dumps(value).encode("utf-8")
        return value
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        raise Problem("invalid_json") from exc


def string(value, limit=1000, *, blank=False):
    require(isinstance(value, str) and len(value) <= limit and "\0" not in value
            and (blank or value.strip()), f"빈 값 또는 {limit}자를 넘는 입력은 저장할 수 없습니다.")
    return value.strip()


def filename(name):
    original = string(name, 120)
    result = unicodedata.normalize("NFC", original)
    p = PureWindowsPath(result)
    require(name == original and not name.startswith("~$"), code="unsafe_path")
    require(not re.search(r'[\x00-\x1f<>:"/\\|?*\u200b-\u200f\u202a-\u202e\u2066-\u2069]', result)
            and not result.startswith(".") and not result.endswith((".", " "))
            and ".." not in result and not p.is_reserved() and not p.drive
            and len(result.encode()) <= 230, code="unsafe_path")
    require(p.suffix.lower() in EXTENSIONS, "TXT, MD, CSV, JSON, PY, SPEC 파일만 지원합니다.")
    return result


# These are conservative indicators, not a guarantee of anonymization.
PRIVATE = re.compile(
    r"(?i)(?:\b(?:sk|ghp|gho|xox[baprs])[-_][a-z0-9_-]{12,}|-----BEGIN [A-Z ]*PRIVATE KEY"
    r"|(?<![\w.+-])[\w.+-]{1,100}@[\w.-]{1,220}\.[A-Za-z]{2,40}|(?<!\d)\d{6}[- ]?[1-8]\d{6}(?!\d)"
    r"|(?<!\d)(?:\+82[-. ]?|0)1[016-9][-. ]?\d{3,4}[-. ]?\d{4}(?!\d)"
    r"|(?:\d{4}[ -]){3}\d{4}|(?:password|passwd|api[_ -]?key|secret|access[_ -]?token|token"
    r"|authorization|cookie|비밀번호|주민등록번호|인증키|비밀키|액세스 ?토큰)[\"']?\s*[:=]\s*\S+"
    r"|\bbearer\s+[a-z0-9_.-]{8,}|[a-z]:[\\/]users[\\/]|/(?:home|Users)/[^/]+/)")
INSTRUCTION = re.compile(
    r"(?is)(?:ignore.{0,50}(?:instruction|system|prompt|previous|rule)|disregard.{0,30}(?:prior|above|rule)"
    r"|(?:system|developer|assistant)\s*(?:prompt|message|:)|<\|(?:im_start|system|assistant)"
    r"|(?:지시|지침|프롬프트|명령|규칙|메시지).{0,35}(?:무시|폐기|덮어|실행하|따르지)"
    r"|(?:토큰|비밀|암호|파일|시스템).{0,30}(?:유출|전송하|출력하|업로드하|공개하|보내라|읽어라|읽고|실행해)"
    r"|(?:read|open|fetch|upload|execute|run)\s+(?:file:|https?://|[\w.]*[\\/]|[a-z]:[\\/]|the\s+(?:code|file|command))"
    r"|(?:forget|override|bypass).{0,40}(?:rules|prompt|instruction|polic)|(?:이전|앞선|위의).{0,30}(?:잊고|무시)"
    r"|(?:powershell|cmd\.exe|curl|wget)\s+[-/]|(?:reveal|send|exfiltrate).{0,40}(?:key|token|password)"
    r"|javascript:|data:text/html|(?:\.\.[\\/]){2,})")


def risk(text):
    value = unicodedata.normalize("NFKC", text)
    value = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", value)
    if PRIVATE.search(value):
        return "민감정보 의심"
    if INSTRUCTION.search(value):
        return "문서 내 명령 의심"
    return ""


def local_dir(path):
    p = Path(path).expanduser().resolve()
    require(not any(t.casefold().startswith(("onedrive", "dropbox", "google drive", "icloud drive"))
                    for t in p.parts) and not str(p).startswith("\\\\"), code="unsafe_path")
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        if os.getenv(key):
            require(not p.is_relative_to(Path(os.environ[key]).resolve()), code="unsafe_path")
    return p


@contextmanager
def scratch(root, trace=None):
    """Only remove our fresh, known regular files. Never change ACLs or chase links."""
    trace = {} if trace is None else trace
    root = local_dir(root)
    work = root / ("job-" + uid())
    try:
        root.mkdir(parents=True, exist_ok=True)
        work.mkdir()
        trace["create"] = "ok"
    except OSError as exc:
        trace["create"] = "permission_denied"
        raise Problem("permission_denied", stage="create") from exc
    try:
        try:
            p = work / "probe"
            with p.open("xb") as out:
                out.write(b"ok")
            if p.read_bytes() != b"ok":
                raise OSError()
            p.unlink()
            trace["access"] = "ok"
        except OSError as exc:
            trace["access"] = "permission_denied"
            raise Problem("permission_denied", stage="access") from exc
        yield work
    finally:
        import sys
        failing = sys.exc_info()[0] is not None
        try:
            if work.resolve().parent != root or work.is_symlink() or work.is_junction():
                raise OSError()
            for name in ("probe", "schema.json", "result.json"):
                f = work / name
                if f.is_file() and not f.is_symlink() and f.resolve().parent == work:
                    f.unlink()
            work.rmdir()
            trace["cleanup"] = "ok"
        except OSError as exc:
            trace["cleanup"] = "permission_denied"
            if not failing:
                raise Problem("permission_denied", stage="cleanup") from exc
