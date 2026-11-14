# immich-caption-colab の作業ルール

広山ゆう（hiroyamayu）の、Immich の写真に日本語の説明文を付ける仕組みのひな形。**公開する前提で書く。**記事の原稿は別のリポジトリ（hiroyamayu/zenn-content）にある。

## 出してはいけないもの

- 家族の名前・学校名・幼稚園名・市町村名、Immich のユーザー名
- IP アドレス、Tailscale のホスト名、ドメイン、メールアドレス
- API キー・トークン・パスワード、実際の `.env` の中身
- **家族の写真と、写真から作った説明文。**ノートブックは、実行結果をすべて消した状態で入れる。例に使う画像は、作り物か、権利の切れたものだけにする
- 家の手順書のリポジトリ（非公開）の名前・リンク・実際の設定。ひな形は最小の例として書く

## 作り方

- 読者がそのまま動かせる最小の形にする。写真だけを扱う（動画は入れない）
- `caption.py` は Python の標準ライブラリだけで動くようにする（Pillow は、あれば使う）
- Immich の API だけを使い、データベースには触らない
- 人が書いた説明を上書きしない。確かめられないときは書かない
- 変えたら `python3 tests/test_flow.py` が通ることを確かめる

## 公開の流れ

- Claude は作業用ブランチ（`claude/…`）から PR を出し、`main` へのマージは持ち主がする
- コミットの作者は `hiroyamayu <302010674+hiroyamayu@users.noreply.github.com>`
- 持ち主が実機（本物の Immich と Colab）で通しの確認をしてから、公開に切り替える

## Muse（モコ）との連携

- 仕組みと引き継ぎ台帳は、原稿側のリポジトリ（zenn-content）の `notes/muse-collaboration.md` と `notes/muse-handoff.md` にある
- このリポジトリに関わる状態や依頼も、連携ノート（zenn-content 側）に集約する
