"""Test the real local HTTP boundary using a fresh loopback port and an empty database."""
import http.client
import io
import threading
import zipfile

from app import Application, ASSETS, LIMIT, LocalServer
from megafolder.safety import dumps, strict_json
from tests.common import LocalCase


class Web(LocalCase):
    def setUp(self):
        super().setUp()
        self.app = Application(self.root)
        self.server = LocalServer(self.app)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(.015,), daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        self.headers = {"Content-Type": "application/json", "Origin": self.server.origin,
                        "X-MegaFolder": self.app.nonce}

    def stop(self):
        self.server.shutdown()
        self.thread.join(2)
        self.server.server_close()
        self.assertFalse(self.thread.is_alive())

    def request(self, path, method="GET", data=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        try:
            c.request(method, path, body=data, headers=headers or {})
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()

    def call(self, route, status=200, **data):
        got, h, result = self.request("/api/"+route, "POST", dumps(data).encode(), self.headers)
        self.assertEqual(got, status, result[:200])
        if h.get_content_type() == "application/zip":
            self.assertIn("attachment", h["Content-Disposition"])
            return result
        self.assertEqual(h.get_content_type(), "application/json")
        return strict_json(result)

    def test_loopback_assets_csp_nonce(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for path in [*ASSETS, "/health"]:
            status, h, body = self.request(path)
            self.assertEqual(status, 200)
            self.assertEqual(h["Cache-Control"], "no-store")
            self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
            self.assertIn("connect-src 'self'", h["Content-Security-Policy"])
            self.assertNotIn("Access-Control-Allow-Origin", h)
            if path == "/":
                self.assertIn(self.app.nonce.encode(), body)
                self.assertNotIn(b"__NONCE__", body)
            else:
                self.assertNotIn(self.app.nonce.encode(), body)

    def test_no_file_server_or_unauthenticated_state(self):
        for path in ("/api/state", "/../app.py", "/_local/workspace.sqlite3",
                     "/%2e%2e/README.md", "/web/", "/app.js?x=1", "/robots.txt"):
            self.assertEqual(self.request(path)[0], 404)
        self.assertEqual(self.request("/health", headers={"Host": "example.invalid"})[0], 403)
        for bad in ({"Origin":"null"}, {"Origin": "https://example.invalid"}, {"Host":"localhost"},
                    {"X-MegaFolder": "unknown"}, {"X-MegaFolder": ""}, {"Sec-Fetch-Site":"cross-site"},
                    {"Content-Type":"text/plain"}, {"Transfer-Encoding":"chunked"}):
            self.assertEqual(self.request("/api/state", "POST", b"{}", {**self.headers, **bad})[0], 403)

    def test_malformed_json_size_and_error_hygiene(self):
        for data in (b"{", b"\x80", b'{"a":1,"a":2}', b'{"v":NaN}'):
            status, _, result = self.request("/api/save", "POST", data, self.headers)
            self.assertEqual(status, 400)
            self.assertEqual(strict_json(result)["code"], "invalid_json")
            self.assertNotIn(str(self.root).encode(), result)
        status, _, _ = self.request("/api/save", "POST", b"{}", {**self.headers, "Content-Length": str(LIMIT+1)})
        self.assertEqual(status, 413)
        self.call("save", 409, pid=self.pid, files=[])
        self.call("absent", 404, pid=self.pid, rev=0)

    def test_http_create_review_approve_preview_download(self):
        pid = self.call("create", name="새 작업", goal="승인 흐름 점검")["pid"]
        item = dict(name="노트.md", source="Gemini", text="초겨울 행사 일정입니다.")
        new = self.call("save", pid=pid, rev=0, files=[item])["added"][0]
        self.call("save", 409, pid=pid, rev=0, files=[item])
        self.call("version", pid=pid, rev=1, action="approve", vid=new["versionId"], note="일정 확인")
        self.call("change", pid=pid, rev=2, text="행사 담당을 변경한다")
        s = self.call("state", pid=pid)
        self.assertEqual(s["files"][0]["state"], "검토")
        self.assertNotIn("text", s["files"][0])
        self.assertEqual(self.call("body", pid=pid, vid=new["versionId"])["body"], item["text"])
        self.call("body", 404, pid=self.pid, vid=new["versionId"])
        self.call("handoff", 400, pid=pid, rev=3, mode="final")
        self.call("resolve", pid=pid, rev=3, vid=new["versionId"], note="담당자가 적히지 않은 일정이므로 유지")
        preview = self.call("handoff", pid=pid, rev=3, mode="final")
        self.call("zip", 409, pid=pid, rev=3, mode="final", token="old")
        payload = self.call("zip", pid=pid, rev=3, mode="final", token=preview["token"])
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            self.assertEqual(z.read("HANDOFF.md").decode(), preview["text"])
            self.assertEqual(z.read("files/v1/노트.md").decode(), item["text"])
            self.assertIsNone(z.testzip())

    def test_approval_of_changes_never_dispatches_without_permission(self):
        pid = self.call("demo", group="B", variant="base")["pid"]
        data = self.call("state", pid=pid)
        self.call("change", pid=pid, rev=1, text=data["project"]["draft"])
        self.call("resume", pid=pid)
        s = self.call("state", pid=pid, origin="ai")
        self.assertEqual(s["jobs"][0]["requests"], 0)
        self.assertEqual(s["jobs"][0]["state"], "waiting")
        self.assertTrue(all(f["state"] == "미검사" for f in s["files"]))
        self.assertFalse(s["ai"]["enabled"])

    def test_tags_are_data_and_not_initial_markup(self):
        text = '<img src="x" onerror="bad()"> & <script>bad()</script>'
        pid = self.call("create", name=text)["pid"]
        vid = self.call("save", pid=pid, rev=0, files=[dict(name="문장.txt", text=text)])["added"][0]["versionId"]
        self.assertEqual(self.call("body", pid=pid, vid=vid)["body"], text)
        self.assertNotIn(text.encode(), self.request("/")[2])
        js = self.request("/app.js")[2].decode()
        self.assertNotRegex(js, r"\b(?:eval|new Function)\s*\(")
        self.assertIn("esc(", js)
