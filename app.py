"""MegaFolder AI — single-user, loopback-only web app. Python 3.12+."""
from __future__ import annotations

import argparse
import hmac
import secrets
import sqlite3
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from megafolder import __version__
from megafolder.bridge import Bridge
from megafolder.handoff import build
from megafolder.trials import TrialBook
from megafolder.safety import BASE, MESSAGES, Problem, dumps, require, strict_json, local_dir, uid
from megafolder.workspace import Workspace, INBOX, preview_example

ASSETS = {"/verify": ("trials.html", "text/html"), "/trials.js": ("trials.js", "text/javascript"),
          "/trials.css": ("trials.css", "text/css"),
          "/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/brand.svg": ("brand.svg", "image/svg+xml"),
          "/icons.svg": ("icons.svg", "image/svg+xml"), "/mesh.svg": ("mesh.svg", "image/svg+xml"),
          "/home.css": ("home.css", "text/css"), "/connections.css": ("connections.css", "text/css")}
LIMIT = 10 * 1024 * 1024


class Application:
    def __init__(self, data, studio=False):
        self.studio = studio
        root = local_dir(data)
        self.archive = root / "workspace.sqlite3" if studio else None
        self.ws = Workspace(root / "studio" / uid() if studio else root)
        self.ai = Bridge(self.ws)
        self.trials = TrialBook(self.ai)
        self.nonce = secrets.token_urlsafe(32)

    def dispatch(self, op, body):
        require(type(body) is dict)
        a = self.ai
        ws = self.ws
        pid, rev = body.get("pid", INBOX), body.get("rev")
        require(type(pid) is str)
        origin = body.get("origin", "local")
        require(origin in ("local", "ai"))
        if op == "trials":
            return self.trials.status(self.archive)
        if self.studio:
            require(op not in ("trial_start","trial_balance","check","enable","resume","rehearsal"),
                    code="studio_readonly")
        if op == "trial_start":
            return self.trials.start(body["tool"], body["scenario"], body.get("checks"),
                                     body.get("before"), body.get("fingerprint"))
        if op == "trial_balance":
            return self.trials.confirm(body["id"], body.get("balance"), body.get("after"))
        if op == "state":
            ai = a.status(pid)
            ai["availableProof"] = {} if self.studio else self.trials.reusable()
            view = ws.snapshot(pid,origin)
            self.trials.attach_comparison(view,self.archive)
            return {**view,"ai":ai,"errors":MESSAGES,"version":__version__,"studio":self.studio}
        if op == "preview":
            return preview_example(body.get("group"), body.get("variant"))
        if op == "body":
            return ws.body(pid, body["vid"])
        if op == "demo":
            return {"pid": ws.demo(body.get("group", "B"), body.get("variant", "base"))}
        if op == "create":
            return {"pid": ws.create(body["name"], body.get("goal", ""))}
        if op == "check":
            a.inspect()
            return {"ok": True}
        if op == "disable":
            a.disable(pid)
            return {"ok": True}
        if op == "resume":
            a.resume(pid)
            return {"ok": True}
        require(type(rev) is int, code="stale")
        if op == "reset_demo":
            return {"pid":ws.reset_demo(pid,rev)}
        if op == "enable":
            if body["tool"] not in a.status(pid)["demos"]:
                self.trials.reauthorize(body["tool"],body.get("checks"),body.get("after"))
            a.enable(pid, rev, body["tool"], body.get("checks"), body.get("after"),
                     body["vids"], body.get("choices", []), body.get("future", False))
            return {"ok": True}
        if op in ("handoff", "zip"):
            return build(ws, pid, rev, origin, body.get("mode", "review"), body.get("selected"),
                         body.get("instruction", ""), body.get("token"), archive=op == "zip")
        result = {"ok": True}
        if op == "save":
            result = ws.save(pid, body["files"], rev)
        elif op == "settings":
            a.disable(pid)
            ws.edit_project(pid, rev, body["name"], body.get("goal", ""), body.get("next", ""),
                            body.get("tool", "codex"), body.get("cross", False))
        elif op == "assign":
            ws.assign(pid, body["doc"], body["target"], rev)
        elif op == "version":
            ws.version(pid, body["vid"], body["action"], rev, body.get("note", ""))
        elif op == "scope":
            ws.set_scope(pid, rev, body["vids"])
            a.disable(pid)
        elif op == "change":
            result["changed"] = ws.change(pid, body["text"], rev)
        elif op == "vote":
            ws.vote(pid, rev, body["edge"], body["decision"], origin, body.get("manual") is True)
        elif op == "resolve":
            ws.resolve(pid, rev, body["vid"], origin, body.get("note", ""))
        else:
            raise Problem("not_found")
        if op in ("save", "change", "vote", "version"):
            a.resume(pid, explicit=False)
        return result


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, app, port=0):
        self.app = app
        super().__init__(("127.0.0.1", port), Handler)
        self.host = "127.0.0.1:" + str(self.server_port)
        self.origin = "http://" + self.host

    def server_close(self):
        self.app.ai.closed = True
        super().server_close()

    def handle_error(self, request, client_address):
        # No unredacted request, filename, or CLI output goes to logs.
        pass


class Handler(BaseHTTPRequestHandler):
    server_version = "MegaFolder"
    sys_version = ""
    timeout = 15

    def log_message(self, *args):
        pass

    def emit(self, obj, status=200, mime="application/json"):
        data = obj if isinstance(obj, bytes) else dumps(obj).encode("utf8")
        self.send_response(status)
        self.send_header("Content-Type", mime + ("" if mime == "application/zip" else "; charset=utf-8"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; "
                         "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
                         "connect-src 'self'; img-src 'self' data:; frame-src 'none'")
        if mime == "application/zip":
            self.send_header("Content-Disposition", 'attachment; filename="MegaFolder_HANDOFF.zip"')
        self.end_headers()
        self.wfile.write(data)

    def host_ok(self):
        return (self.client_address[0] == "127.0.0.1"
                and self.headers.get_all("Host") == [self.server.host])

    def do_GET(self):
        if not self.host_ok():
            return self.emit({"code": "forbidden"}, 403)
        if self.path == "/health":
            return self.emit({"name": "MegaFolder AI", "version": __version__})
        if self.path not in ASSETS:
            return self.emit({"code": "not_found"}, 404)
        fn, mime = ASSETS[self.path]
        content = (BASE / "web" / fn).read_bytes()
        if self.path == "/":
            content = content.replace(b"__NONCE__", self.server.app.nonce.encode("ascii"))
        self.emit(content, mime=mime)

    def do_POST(self):
        app = self.server.app
        if not (self.host_ok() and self.headers.get_all("Origin") == [self.server.origin]
                and self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
                and self.headers.get_content_type() == "application/json"
                and hmac.compare_digest(self.headers.get("X-MegaFolder", "").encode(), app.nonce.encode())
                and self.path.startswith("/api/") and not self.headers.get("Transfer-Encoding")):
            return self.emit({"code": "forbidden", "message": "이 창을 새로고침한 뒤 다시 시도하세요."}, 403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            require(0 < length <= LIMIT and len(self.headers.get_all("Content-Length", [])) == 1, code="size_limit")
            data = strict_json(self.rfile.read(length))
            output = app.dispatch(self.path[5:], data)
            self.emit(output, mime="application/zip" if isinstance(output, bytes) else "application/json")
        except Problem as exc:
            status = {"stale": 409, "not_found": 404, "size_limit": 413}.get(exc.code, 400)
            self.emit(exc.as_dict(), status)
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            self.emit(Problem("bad_input").as_dict(), 400)
        except sqlite3.Error:
            self.emit({"code": "database", "message": "저장소를 사용할 수 없습니다. 남은 공간과 쓰기 권한을 확인하세요."}, 500)
        except OSError:
            self.emit(Problem("permission_denied").as_dict(), 500)
        except Exception:
            self.emit({"code": "internal", "message": "처리를 마치지 못했습니다. 자료 상태를 새로고침하세요."}, 500)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=BASE / "_local")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--connect", action="store_true", help="AI 연결 화면으로 시작합니다. 자동 전송은 하지 않습니다.")
    parser.add_argument("--studio",action="store_true",help="개인 자료와 분리된 빈 시연 환경을 엽니다.")
    args = parser.parse_args()
    try:
        app = Application(args.data,args.studio)
        with LocalServer(app, args.port) as srv:
            start_url = srv.origin + ("/verify" if args.connect else "/")
            print(f"MegaFolder AI {__version__}  |  {start_url}", flush=True)
            print("종료하려면 이 창에서 Ctrl+C를 누르세요. 자료는 로컬에 저장됩니다.", flush=True)
            if not args.no_browser:
                threading.Timer(.4, webbrowser.open, args=(start_url,)).start()
            try:
                srv.serve_forever(.25)
            except KeyboardInterrupt:
                pass
    except (Problem, OSError, sqlite3.Error) as exc:
        print(str(exc) if isinstance(exc, Problem) else "저장 경로 권한 또는 포트를 확인하세요.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
