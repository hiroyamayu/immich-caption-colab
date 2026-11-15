# immich-caption-colab

Immich に入れた写真に、日本語の説明文をまとめて付ける仕組みです。説明文は Immich の「説明」欄に入るので、「運動会」「誕生日ケーキ」のような言葉で、写真をキーワード検索できるようになります。

画像を見て説明文を作る処理は重いので、Google Colab の GPU に任せます。手元のサーバー（NAS など）がするのは、写真の取り出しと、説明文の書き込みだけです。

## 流れ

| 段階 | 場所 | やること |
|---|---|---|
| 1. 書き出し | 手元 | 説明が空の写真のプレビューを縮め、2,000 枚ずつ tar（シャード）にまとめる |
| 2. 送る | 手元 → Google ドライブ | シャードを、ドライブの `immich-caption/in/` に置く |
| 3. 説明文を作る | Colab（GPU） | ノートブックがシャードを読み、Qwen3-VL で説明文を作って `immich-caption/out/` に書く |
| 4. 取ってくる | Google ドライブ → 手元 | `out/` を手元に持ってくる |
| 5. 書き込み | 手元 | Immich の API で「説明」欄に書く |

決めていること：

- **人が書いた説明は上書きしません。**書き出すのは説明が空の写真だけで、書き込む直前にも、もう一度空かどうかを確かめます
- **あとから消せます。**どの写真に何を書いたかを台帳（`work/ledger.sqlite`）に残していて、`revert` で自動の分だけ消せます。そのあと人が書き換えた説明は残します
- **写真は外部の API に送りません。**通るのは、自分の Google ドライブと、自分のアカウントの Colab の中だけです
- **動画は対象外です。**代表の 1 コマだけでは、途中の出来事を拾えないためです
- 使うのは Immich の API だけで、データベースには触りません

## 用意するもの

| もの | 補足 |
|---|---|
| Immich | 写真が入っていること |
| Python 3 | Immich に届く PC やサーバー。標準ライブラリだけで動きます。Pillow を入れると、送る画像が小さくなります（`pip install Pillow`） |
| Google ドライブ | シャードの置き場。縮めた写真は 1 枚 80KB ほどで、1 万枚で 1GB 弱です |
| Google Colab の GPU | T4・L4 では小さいモデル（4B）、A100 では大きいモデル（8B）を自動で選びます |

## 手順

### 1. API キーを作る

Immich の「アカウント設定 → API キー」で、新しいキーを作ります。権限は `asset.read`・`asset.view`・`asset.update` の 3 つです。対象になるのは、そのキーを作ったユーザーの写真です。

```bash
export IMMICH_URL=http://<サーバーの IP>:2283
export IMMICH_API_KEY=<作ったキー>
```

### 2. 書き出す

```bash
python3 caption.py export --dry-run     # 枚数を数えるだけ
python3 caption.py export --limit 200   # お試し（200 枚）
python3 caption.py export               # 残り全部
```

`work/in/` に `shard_00001.tar` のようなファイルができます。

`IMMICH_URL` は、このスクリプトを動かす場所から届く URL にします。Immich を Tailscale などの中に置いている場合、ブラウザで開くときの URL は、サーバーの中からは届かないことがあります（わが家がそうでした）。そのときは、Docker のネットワークの中のアドレスを使います。

```bash
# Immich のポート（2283）を持っているコンテナのアドレスを調べる
docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' <コンテナ名>
export IMMICH_URL=http://<出てきたアドレス>:2283
```

このアドレスは、コンテナを作り直すと変わることがあります。

### 3. Google ドライブに送る

`work/in/` の中身を、ドライブの `immich-caption/in/` に置きます。ブラウザでアップロードしても、[rclone](https://rclone.org/) を使っても構いません。枚数が少ないうちは、サーバーから PC に持ってきて、ブラウザでアップロードするのが手軽です。

```bash
rclone copy work/in gdrive:immich-caption/in
```

このリポジトリの `immich_caption_colab.ipynb` も、ドライブの `immich-caption/` に置きます。

### 4. Colab で説明文を作る

ドライブでノートブックを右クリックし、「アプリで開く → Google Colaboratory」を選びます。GPU を選んで、上から順に実行します。途中で切れても、もう一度上から実行すれば続きから動きます。

### 5. 取ってきて、書き込む

```bash
rclone copy gdrive:immich-caption/out work/out
python3 caption.py status               # 進み具合
python3 caption.py import --dry-run     # 書き込まずに、最初の 10 件を表示
python3 caption.py import               # Immich の「説明」に書き込む
```

`import` は何度動かしてもよく、結果が届いた分だけを書き込みます。

### やり直したいとき

```bash
python3 caption.py revert --dry-run     # 消す枚数を数えるだけ
python3 caption.py revert               # 自動で書いた説明を消す
```

## 注意

- **ノートブックに写真を残さないでください。**設定の `SHOW_SAMPLES` を `True` にすると、写真と説明文の見本を表示します。表示した写真は実行結果としてノートブックに残るので、見終わったら「編集 → 出力をすべて消去」で消してください
- 説明文は AI が作るので、まちがいが混ざります。プロンプトでは、人の名前・年齢・続柄を推測させないようにしています
- Colab の利用規約と料金は、使う前に確かめてください

## テスト

本物の Immich も GPU も使わずに、書き出し → 書き込み → やり直しを通しで確かめます。

```bash
python3 tests/test_flow.py
```

## 動作を確かめた版

2026-11-16 に、家の NAS で、写真 85 枚を書き出し → Colab → 書き込みまで通しで動かしました。

| もの | 版 |
|---|---|
| Immich | 3.4.1 |
| Python（書き出し・書き込み） | 3.11.2 |
| Pillow | 9.4.0 |
| モデル（Colab） | Qwen/Qwen3-VL-4B-Instruct |
