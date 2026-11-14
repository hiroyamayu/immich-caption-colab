#!/usr/bin/env python3
"""caption.py を、作り物の Immich（このファイルの中の小さなサーバー）で通しで確かめる。

  python3 tests/test_flow.py

本物の Immich も GPU も使わない。Colab の代わりに、決まった説明文を out/ に書く。
"""
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:                       # Pillow があれば本物の JPEG を作る（caption.py が縮めるので）
    import io
    from PIL import Image
    _b = io.BytesIO()
    Image.new("RGB", (1440, 1080), (120, 160, 200)).save(_b, "JPEG")
    JPEG = _b.getvalue()
except ImportError:
    JPEG = b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9"
# 写真 5 枚：a・b・e は説明なし、c は人が書いた説明あり、d は動画
ASSETS = {
    "a": {"type": "IMAGE", "desc": ""}, "b": {"type": "IMAGE", "desc": ""},
    "c": {"type": "IMAGE", "desc": "人が書いた説明"}, "d": {"type": "VIDEO", "desc": ""},
    "e": {"type": "IMAGE", "desc": ""},
}
PUTS = []


def dto(i):
    a = ASSETS[i]
    return {"id": i, "type": a["type"], "isTrashed": a.get("trashed", False), "exifInfo": {"description": a["desc"]}}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")

    def do_POST(self):
        assert self.headers["x-api-key"] == "test-key"
        req = self.body()
        ids = sorted(ASSETS)
        start = int(req.get("cursor") or 0)          # 2 件ずつ返して、ページ送りを確かめる
        nxt = str(start + 2) if start + 2 < len(ids) else None
        self.send(200, {"albums": {}, "assets": {"items": [dto(i) for i in ids[start:start + 2]], "nextCursor": nxt}})

    def do_GET(self):
        i = self.path.split("/")[3].split("?")[0]
        if i not in ASSETS:
            return self.send(404, {})
        if "/thumbnail" in self.path:
            assert "size=preview" in self.path
            return self.send(200, JPEG, "image/jpeg")
        self.send(200, dto(i))

    def do_PUT(self):
        i = self.path.split("/")[3]
        ASSETS[i]["desc"] = self.body()["description"]
        PUTS.append(i)
        self.send(200, dto(i))


def run(work, port, *args):
    env = {**os.environ, "IMMICH_URL": f"http://127.0.0.1:{port}", "IMMICH_API_KEY": "test-key", "WORK": work}
    r = subprocess.run([sys.executable, os.path.join(ROOT, "caption.py"), *args], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout


def main():
    srv = HTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as work:
        assert "3 枚" in run(work, port, "export", "--dry-run")
        run(work, port, "export", "--shard-size", "2")
        tars = sorted(os.listdir(os.path.join(work, "in")))
        assert tars == ["shard_00001.tar", "shard_00002.tar"], tars
        names = [m.name for t in tars for m in tarfile.open(os.path.join(work, "in", t)).getmembers()]
        assert names == ["a.jpg", "b.jpg", "e.jpg"], names      # 説明のある c と、動画の d は入らない
        assert "0 枚" in run(work, port, "export", "--dry-run")  # 2 回目は増えない

        # Colab の代わり。e は空の説明（失敗）を返す
        os.makedirs(os.path.join(work, "out"))
        with open(os.path.join(work, "out", "shard_00001.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"id": "a", "caption": "説明： 公園で 遊ぶ子ども", "model": "m"}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"id": "b", "caption": "海辺の写真", "model": "m"}, ensure_ascii=False) + "\n")
        with open(os.path.join(work, "out", "shard_00002.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"id": "e", "caption": "", "model": "m"}) + "\n")

        ASSETS["b"]["desc"] = "あとから人が書いた"                 # 書き出しのあとに、人が説明を書いた
        run(work, port, "import", "--dry-run")
        assert PUTS == []
        out = run(work, port, "import")
        assert PUTS == ["a"], PUTS
        assert ASSETS["a"]["desc"] == "公園で 遊ぶ子ども"
        assert ASSETS["b"]["desc"] == "あとから人が書いた"         # 上書きしない
        assert "飛ばした: 1 枚" in out, out
        assert "0 枚" in run(work, port, "import").splitlines()[0]  # 2 回目は何もしない

        run(work, port, "revert")
        assert ASSETS["a"]["desc"] == "" and ASSETS["b"]["desc"] == "あとから人が書いた"
        run(work, port, "status")

        # 届かない URL のときは、長いエラーではなく、短い案内で止まる
        env = {**os.environ, "IMMICH_URL": "http://no-such-host.invalid:2283", "IMMICH_API_KEY": "k", "WORK": work}
        r = subprocess.run([sys.executable, os.path.join(ROOT, "caption.py"), "export", "--dry-run"],
                           env=env, capture_output=True, text=True)
        assert r.returncode != 0 and "Immich に届きません" in r.stderr and "Traceback" not in r.stderr, r.stderr
    print("OK")


if __name__ == "__main__":
    main()
