#!/usr/bin/env python3
"""Immich の写真に、日本語の説明文をまとめて付ける。

重い処理（画像を見て説明文を作る）は Google Colab の GPU に任せ、
このスクリプトは Immich からの取り出しと、Immich への書き込みだけをする。

  export  … 説明が空の写真のプレビューを集めて、tar（シャード）にまとめる（work/in/）
  import  … Colab が作った結果（work/out/*.jsonl）を読み、説明が空のままの写真にだけ書き込む
  revert  … このスクリプトが書いた説明を消す（そのあと人が書き換えたものは触らない）
  status  … 進み具合

使うのは Immich の API だけ（データベースには触らない）。環境変数：
  IMMICH_URL      例 http://nas.local:2283
  IMMICH_API_KEY  権限は asset.read・asset.view・asset.update
  WORK            作業フォルダー（省略すると ./work）
"""
import argparse
import glob
import io
import json
import os
import sqlite3
import sys
import tarfile
import time
import urllib.error
import urllib.request
from datetime import datetime

try:                       # Pillow があれば縮めてから送る（無ければプレビューをそのまま送る）
    from PIL import Image, ImageOps
except ImportError:
    Image = None

URL = os.environ.get("IMMICH_URL", "http://localhost:2283").rstrip("/")
KEY = os.environ.get("IMMICH_API_KEY", "")
WORK = os.environ.get("WORK", os.path.join(os.path.dirname(os.path.abspath(__file__)), "work"))
LONG_EDGE = 768            # Colab に送る画像の長辺。プレビュー（1440px）のままだと重い
MAX_CAPTION = 400          # 説明欄に書く最大文字数
PAGE = 250


def now():
    return datetime.now().isoformat(timespec="seconds")


def api(method, path, body=None, raw=False):
    """Immich の API を呼ぶ。(ステータス, 中身) を返す"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{URL}/api{path}", data=data, method=method, headers={
        "x-api-key": KEY, "Accept": "application/octet-stream" if raw else "application/json",
        **({"Content-Type": "application/json"} if data else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            b = r.read()
            return r.status, (b if raw else json.loads(b or b"null"))
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:200].decode(errors="replace")
    except (urllib.error.URLError, OSError) as e:    # 名前が引けない・届かない・時間切れ
        sys.exit(f"Immich に届きません（{URL}）: {getattr(e, 'reason', e)}\n"
                 "IMMICH_URL を確かめてください。このスクリプトを動かす場所から届く URL が必要です")


def ledger():
    """どの写真をどのシャードに入れ、何を書いたかの台帳（手元だけに置く）"""
    os.makedirs(WORK, exist_ok=True)
    con = sqlite3.connect(os.path.join(WORK, "ledger.sqlite"))
    con.execute("""create table if not exists asset(
        id text primary key, shard text, exported_at text,
        caption text, model text, written_at text, skipped text)""")
    return con


def clean(text):
    """改行や余分な空白を詰めて 1 行にする"""
    t = " ".join((text or "").split()).strip()
    for head in ("説明：", "説明:", "説明文：", "説明文:"):
        if t.startswith(head):
            t = t[len(head):].strip()
    return t[:MAX_CAPTION]


def description(asset):
    return ((asset.get("exifInfo") or {}).get("description") or "").strip()


def targets():
    """説明が空の写真を、新しい順に 1 件ずつ返す"""
    cursor, page = None, 1
    while True:
        body = {"size": PAGE, "withExif": True}
        if cursor:
            body["cursor"] = cursor      # Immich 3.2 以降
        else:
            body["page"] = page          # それより前
        code, res = api("POST", "/search/metadata", body)
        if code != 200:
            sys.exit(f"写真の一覧を取れません（{code} {res}）。IMMICH_URL と API キーの権限を確かめてください")
        assets = res["assets"]
        for a in assets["items"]:
            if a.get("type") == "IMAGE" and not a.get("isTrashed") and not description(a):
                yield a["id"]
        if assets.get("nextCursor"):
            cursor = assets["nextCursor"]
        elif assets.get("nextPage"):
            page = int(assets["nextPage"])
        else:
            return


def shrink(jpeg):
    if Image is None:
        return jpeg
    with Image.open(io.BytesIO(jpeg)) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        im.thumbnail((LONG_EDGE, LONG_EDGE))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=85)
        return buf.getvalue()


# ---------------------------------------------------------------- export
def cmd_export(a):
    con = ledger()
    known = {r[0] for r in con.execute("select id from asset")}
    ids = []
    for aid in targets():
        if aid not in known:
            ids.append(aid)
            if a.limit and len(ids) >= a.limit:
                break
    print(f"新しく書き出す対象: {len(ids)} 枚")
    if a.dry_run or not ids:
        return
    if Image is None:
        print("Pillow が無いので、プレビューを縮めずに送ります（pip install Pillow で 1 枚 80KB ほどになります）", file=sys.stderr)

    in_dir = os.path.join(WORK, "in")
    os.makedirs(in_dir, exist_ok=True)
    nums = [int(r[0][6:]) for r in con.execute("select distinct shard from asset where shard is not null")]
    n = max(nums, default=0) + 1
    for i in range(0, len(ids), a.shard_size):
        name = f"shard_{n:05d}"
        path = os.path.join(in_dir, name + ".tar")
        ok, bad = [], 0
        with tarfile.open(path + ".part", "w") as tf:
            for aid in ids[i:i + a.shard_size]:
                code, jpeg = api("GET", f"/assets/{aid}/thumbnail?size=preview", raw=True)
                try:
                    if code != 200:
                        raise ValueError(f"{code}")
                    jpeg = shrink(jpeg)
                except Exception as e:           # プレビューが無い・壊れている
                    print(f"  読めないプレビュー {aid}: {e}", file=sys.stderr)
                    bad += 1
                    continue
                ti = tarfile.TarInfo(f"{aid}.jpg")
                ti.size = len(jpeg)
                ti.mtime = int(time.time())
                tf.addfile(ti, io.BytesIO(jpeg))
                ok.append((aid, name, now()))
        os.replace(path + ".part", path)
        con.executemany("insert into asset(id, shard, exported_at) values(?,?,?)", ok)
        con.commit()
        print(f"{name}: {len(ok)} 枚（読めなかったもの {bad}）")
        n += 1
    print(f"{in_dir} の中身を、Google ドライブの（ノートブックの DRIVE_DIR の）in/ フォルダーに送ってください")


# ---------------------------------------------------------------- import
def load_results():
    res = {}
    for fn in sorted(glob.glob(os.path.join(WORK, "out", "*.jsonl"))):
        with open(fn, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                cap = clean(r.get("caption"))
                if r.get("id") and cap:
                    res[r["id"]] = (cap, r.get("model", ""))
    return res


def cmd_import(a):
    con = ledger()
    res = load_results()
    pending = [aid for (aid,) in con.execute(
        "select id from asset where written_at is null and skipped is null") if aid in res]
    print(f"結果あり・未書き込み: {len(pending)} 枚")
    written = skipped = failed = 0
    for aid in pending:
        cap, model = res[aid]
        code, cur = api("GET", f"/assets/{aid}")     # 書く直前に、いまの説明を確かめる
        reason = None
        if code == 404 or (code == 200 and cur.get("isTrashed")):
            reason = "deleted"
        elif code == 200 and description(cur):
            reason = "has-description"               # 人が書いた説明は上書きしない
        elif code != 200:
            print(f"  確かめられない {aid}: {code} {cur}", file=sys.stderr)
            failed += 1
            continue                                 # 確かめられないときは書かない
        if reason:
            if not a.dry_run:                        # dry-run では台帳も変えない
                con.execute("update asset set skipped=? where id=?", (reason, aid))
            skipped += 1
            continue
        if a.dry_run:
            if written < 10:
                print(f"  {aid} {cap}")
            written += 1
            continue
        code, body = api("PUT", f"/assets/{aid}", {"description": cap})
        if code == 200:
            con.execute("update asset set caption=?, model=?, written_at=? where id=?", (cap, model, now(), aid))
            written += 1
        elif code in (401, 403):
            print(f"API キーが使えません（{code} {body}）。中止します", file=sys.stderr)
            break
        else:
            print(f"  失敗 {aid}: {code} {body}", file=sys.stderr)
            failed += 1
        if written % 200 == 0:
            con.commit()
    con.commit()
    label = "書き込む予定" if a.dry_run else "書き込み"
    print(f"{label}: {written} 枚 / 飛ばした: {skipped} 枚 / 失敗: {failed} 枚")


# ---------------------------------------------------------------- revert
def cmd_revert(a):
    con = ledger()
    rows = con.execute("select id, caption from asset where written_at is not null").fetchall()
    print(f"このスクリプトが書いた説明: {len(rows)} 枚")
    cleared = kept = 0
    for aid, cap in rows:
        code, cur = api("GET", f"/assets/{aid}")
        if code != 200 or description(cur) != cap:   # 消えた写真・人が書き換えた説明はそのまま
            kept += 1
            continue
        if not a.dry_run:
            code, body = api("PUT", f"/assets/{aid}", {"description": ""})
            if code != 200:
                print(f"  失敗 {aid}: {code} {body}", file=sys.stderr)
                continue
            con.execute("update asset set written_at=null, skipped='reverted' where id=?", (aid,))
        cleared += 1
    con.commit()
    print(f"消した: {cleared} 枚 / 残した: {kept} 枚" + ("（dry-run）" if a.dry_run else ""))


# ---------------------------------------------------------------- status
def cmd_status(a):
    con = ledger()
    res = load_results()
    shards = {}
    for shard, aid, w, s in con.execute("select shard, id, written_at, skipped from asset"):
        d = shards.setdefault(shard, [0, 0, 0, 0])
        d[0] += 1
        d[1] += aid in res
        d[2] += w is not None
        d[3] += s is not None
    print("シャード      枚数  結果あり  書き込み済み  飛ばした")
    for shard in sorted(shards):
        d = shards[shard]
        print(f"{shard}  {d[0]:6d}  {d[1]:8d}  {d[2]:12d}  {d[3]:8d}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("--limit", type=int, default=0, help="書き出す枚数の上限（試すとき）")
    e.add_argument("--shard-size", type=int, default=2000)
    e.add_argument("--dry-run", action="store_true", help="枚数を数えるだけ")
    i = sub.add_parser("import")
    i.add_argument("--dry-run", action="store_true", help="書き込まずに最初の 10 件を表示")
    r = sub.add_parser("revert")
    r.add_argument("--dry-run", action="store_true")
    sub.add_parser("status")
    a = p.parse_args()
    if not KEY:
        sys.exit("IMMICH_API_KEY がありません")
    {"export": cmd_export, "import": cmd_import, "revert": cmd_revert, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    main()
