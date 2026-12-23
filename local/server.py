"""'에이전트 테스트' Drive 폴더용 로컬 웹 앱 서버.

gws CLI를 백엔드로 쓴다. 127.0.0.1에서만 열리고, 지정한 루트 폴더 안의 항목만 다룬다.
실행: python server.py   → http://127.0.0.1:8765
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import time
from urllib.parse import parse_qs, urlparse
from urllib.request import urlopen

ROOT_ID = "1a6zK89UDWFmBzKSqBkRIwiPoDGl0oM7h"   # 에이전트 테스트 폴더
ROOT_NAME = "에이전트 테스트"
PORT = 8765
MAX_UPLOAD = 100 * 1024 * 1024
HERE = Path(__file__).resolve().parent
FIELDS = "id,name,mimeType,modifiedTime,size,webViewLink,trashed"
FOLDER = "application/vnd.google-apps.folder"
thumb_cache = {}   # (id, page, size) -> (시각, 바이트, 형식)

allowed = {ROOT_ID}
lock = threading.Lock()


class ApiError(Exception):
    def __init__(self, msg, code=400):
        super().__init__(msg)
        self.code = code


def gws(*args, cwd=None):
    """gws 호출 후 JSON을 돌려준다. 실패하면 ApiError."""
    r = subprocess.run(["gws", *args], capture_output=True, text=True, encoding="utf-8",
                       shell=(os.name == "nt"), timeout=300, cwd=cwd)
    out = r.stdout or ""
    start = out.find("{")
    data = json.loads(out[start:]) if start >= 0 else {}
    if r.returncode != 0 or "error" in data:
        msg = (data.get("error") or {}).get("message") or (r.stderr or "gws 호출 실패")[-300:]
        raise ApiError(msg, 502)
    return data


def p(d):
    return json.dumps(d, ensure_ascii=False)


def in_scope(file_id):
    """루트 폴더 아래에 있는 항목만 허용한다."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,80}", file_id or ""):
        raise ApiError("잘못된 ID입니다.")
    with lock:
        if file_id in allowed:
            return
    cur, hops = file_id, 0
    while hops < 8:
        info = gws("drive", "files", "get", "--params", p({"fileId": cur, "fields": "id,parents"}))
        parents = info.get("parents") or []
        if not parents:
            break
        with lock:
            if parents[0] in allowed:
                allowed.add(file_id)
                return
        cur, hops = parents[0], hops + 1
    raise ApiError("이 폴더 밖의 항목은 다룰 수 없습니다.", 403)


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentTestWeb/1.0"

    def log_message(self, fmt, *a):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % a))

    # ----- 공통 -----
    def _host_ok(self):
        return self.headers.get("Host", "") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}")

    def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _guard(self, post):
        if not self._host_ok():
            self._send(403, {"error": "허용되지 않은 호스트입니다."})
            return False
        if post and self.headers.get("X-Requested-With") != "agent-test-web":
            self._send(403, {"error": "잘못된 요청입니다."})
            return False
        return True

    def _json_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    # ----- GET -----
    def do_GET(self):
        if not self._guard(False):
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                html = (HERE / "index.html").read_text(encoding="utf-8")
                html = html.replace("__ROOT_ID__", ROOT_ID).replace("__ROOT_NAME__", ROOT_NAME)
                return self._send(200, html, "text/html; charset=utf-8")
            if u.path == "/api/list":
                fid = q.get("folder") or ROOT_ID
                in_scope(fid)
                d = gws("drive", "files", "list", "--params", p({
                    "q": f"'{fid}' in parents and trashed=false",
                    "pageSize": 200, "orderBy": "folder,name",
                    "fields": f"files({FIELDS})"}))
                files = d.get("files", [])
                with lock:
                    allowed.update(f["id"] for f in files)
                info = gws("drive", "files", "get", "--params", p(
                    {"fileId": fid, "fields": "id,name,parents"}))
                return self._send(200, {"folder": {"id": fid, "name": info.get("name", ""),
                                                   "parent": None if fid == ROOT_ID else (info.get("parents") or [None])[0]},
                                        "files": files})
            if u.path == "/api/download":
                fid = q.get("id", "")
                in_scope(fid)
                meta = gws("drive", "files", "get", "--params", p({"fileId": fid, "fields": "id,name,mimeType"}))
                if meta["mimeType"].startswith("application/vnd.google-apps"):
                    raise ApiError("Google 문서 형식은 '열기'로 Drive에서 여세요.")
                with tempfile.TemporaryDirectory() as td:
                    out = Path(td) / "dl.bin"
                    r = subprocess.run(["gws", "drive", "files", "get", "--params",
                                        p({"fileId": fid, "alt": "media"}), "--output", "dl.bin"],
                                       capture_output=True, text=True, encoding="utf-8",
                                       shell=(os.name == "nt"), timeout=300, cwd=td)
                    if r.returncode != 0 or not out.exists():
                        raise ApiError("내려받지 못했습니다.", 502)
                    data = out.read_bytes()
                from urllib.parse import quote
                return self._send(200, data, meta["mimeType"] or "application/octet-stream", {
                    "Content-Disposition": "attachment; filename*=UTF-8''" + quote(meta["name"])})
            if u.path == "/api/deck":
                fid = q.get("id", "")
                in_scope(fid)
                d = gws("slides", "presentations", "get", "--params", p({
                    "presentationId": fid,
                    "fields": "title,slides(objectId,pageElements(shape(placeholder(type),text(textElements(textRun(content))))))"}))
                slides = []
                for s in d.get("slides", []):
                    title, lines = None, []
                    for e in s.get("pageElements", []):
                        sh = e.get("shape") or {}
                        txt = "".join(t.get("textRun", {}).get("content", "")
                                      for t in (sh.get("text") or {}).get("textElements", [])).strip()
                        if not txt:
                            continue
                        if (sh.get("placeholder") or {}).get("type") in ("TITLE", "CENTERED_TITLE") and title is None:
                            title = txt.replace("\n", " ").replace("\x0b", " ")
                        else:
                            lines.append(txt[:400])
                    if title is None and lines:
                        title = lines.pop(0)
                    slides.append({"id": s["objectId"], "title": title or "(제목 없음)", "text": lines[:12]})
                return self._send(200, {"title": d.get("title", ""), "slides": slides})
            if u.path == "/api/thumb":
                fid, page, size = q.get("id", ""), q.get("page", ""), q.get("size", "MEDIUM")
                in_scope(fid)
                if not re.fullmatch(r"[A-Za-z0-9_:-]{1,60}", page) or size not in ("SMALL", "MEDIUM", "LARGE"):
                    raise ApiError("잘못된 요청입니다.")
                key = (fid, page, size)
                hit = thumb_cache.get(key)
                if not hit or time.time() - hit[0] > 120:
                    d = gws("slides", "presentations", "pages", "getThumbnail", "--params", p({
                        "presentationId": fid, "pageObjectId": page,
                        "thumbnailProperties.thumbnailSize": size, "thumbnailProperties.mimeType": "PNG"}))
                    url = d.get("contentUrl", "")
                    host = urlparse(url).hostname or ""
                    if urlparse(url).scheme != "https" or not host.endswith("googleusercontent.com"):
                        raise ApiError("썸네일 주소가 올바르지 않습니다.", 502)
                    with urlopen(url, timeout=30) as r:
                        hit = (time.time(), r.read(), r.headers.get_content_type())
                    thumb_cache[key] = hit
                return self._send(200, hit[1], hit[2], {"Cache-Control": "private, max-age=120"})
            self._send(404, {"error": "없는 경로입니다."})
        except ApiError as e:
            self._send(e.code, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"error": f"서버 오류: {e}"})

    # ----- POST -----
    def do_POST(self):
        if not self._guard(True):
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/api/upload":
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_UPLOAD:
                    raise ApiError("파일 크기는 1바이트 이상 100MB 이하여야 합니다.", 413)
                parent = q.get("folder") or ROOT_ID
                in_scope(parent)
                name = (q.get("name") or "").strip()
                if not name or "/" in name or "\\" in name:
                    raise ApiError("파일 이름이 올바르지 않습니다.")
                with tempfile.TemporaryDirectory() as td:
                    path = Path(td) / "upload.bin"
                    left = n
                    with open(path, "wb") as f:
                        while left > 0:
                            chunk = self.rfile.read(min(1 << 20, left))
                            if not chunk:
                                raise ApiError("업로드가 중간에 끊겼습니다.")
                            f.write(chunk)
                            left -= len(chunk)
                    mime = q.get("type") or "application/octet-stream"
                    d = gws("drive", "files", "create", "--upload", "upload.bin",
                            "--upload-content-type", mime,
                            "--json", p({"name": name, "parents": [parent]}),
                            "--params", p({"fields": FIELDS}), cwd=td)
                with lock:
                    allowed.add(d["id"])
                return self._send(200, d)
            body = self._json_body()
            if u.path == "/api/folder":
                parent = body.get("parent") or ROOT_ID
                in_scope(parent)
                name = (body.get("name") or "").strip()
                if not name:
                    raise ApiError("폴더 이름을 입력하세요.")
                d = gws("drive", "files", "create",
                        "--json", p({"name": name, "mimeType": FOLDER, "parents": [parent]}),
                        "--params", p({"fields": FIELDS}))
                with lock:
                    allowed.add(d["id"])
                return self._send(200, d)
            if u.path == "/api/rename":
                in_scope(body.get("id"))
                name = (body.get("name") or "").strip()
                if not name:
                    raise ApiError("이름을 입력하세요.")
                d = gws("drive", "files", "update", "--params", p({"fileId": body["id"], "fields": FIELDS}),
                        "--json", p({"name": name}))
                return self._send(200, d)
            if u.path == "/api/trash":   # 영구 삭제가 아니라 휴지통 이동. restore=true면 되돌린다.
                in_scope(body.get("id"))
                if body["id"] == ROOT_ID:
                    raise ApiError("루트 폴더는 지울 수 없습니다.", 403)
                d = gws("drive", "files", "update", "--params", p({"fileId": body["id"], "fields": FIELDS}),
                        "--json", p({"trashed": not body.get("restore")}))
                return self._send(200, d)
            self._send(404, {"error": "없는 경로입니다."})
        except ApiError as e:
            self._send(e.code, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            self._send(500, {"error": f"서버 오류: {e}"})


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"http://127.0.0.1:{PORT}  (Ctrl+C로 종료)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
