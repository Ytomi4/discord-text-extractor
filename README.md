# Discord ユーザー投稿抽出ボット（方式 2）

このリポジトリは、Discord Bot を用いてサーバー内の過去メッセージから特定ユーザーの発言を抽出し、CSV/JSON に保存する最小構成のツールです。

## 機能概要

- 指定したギルド（サーバー）のテキストチャンネル、フォーラムチャンネル（投稿スレッド）、パブリックスレッドを走査
- 指定ユーザー（ID または username#discriminator 風の指定も可）のメッセージのみ抽出
- 期間フィルタ（after/before）やチャンネル除外/対象指定に対応
- 出力: CSV と JSON（どちらか片方のみも可）
- 低速化し過ぎない範囲で Rate Limit に配慮
- 進捗/詳細ログ表示（`--log-level`, `--progress-every`）
- タイムゾーン指定（`--tz`）でローカル日付を正確に絞り込み
- 補助機能: チャンネル一覧（`--list-channels`）、著者別件数の統計（`--stats`）

## 重要: ToS/権限

- ユーザートークンや“セルフ Bot”は利用しません（ToS 違反）。必ず Bot トークンを用います。
- Bot には最低限、以下の権限が必要です:
  - View Channels
  - Read Message History
  - Send Messages（ログ通知が不要なら不要）
- メッセージ内容の取得には Message Content Intent を有効化してください（Developer Portal > Bot > Privileged Gateway Intents）。
- Bot が閲覧可能なチャンネルのみ取得対象です。プライベートチャンネルは権限付与が必要です。

## セットアップ手順

1. Discord Developer Portal でアプリ/ボットを作成

   - Bot を作成し、"MESSAGE CONTENT INTENT" を有効化
   - OAuth2 > URL Generator から bot スコープ + 必要権限を付けて、対象サーバーに招待

2. トークンを環境変数で設定

   - Linux (bash):
     ```bash
     export DISCORD_BOT_TOKEN="<your-bot-token>"
     ```

3. 依存関係をインストール

   ```bash
   cd discord_user_extract
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -U pip
   pip install -r requirements.txt
   ```

4. 使い方（例）

   - ユーザー ID で抽出（推奨）:
     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --user-id <USER_ID> \
       --after 2024-01-01 \
       --before 2025-08-01 \
       --out csv json \
       --out-dir outputs
     ```
   - username での解決（見つからない場合があるため ID 推奨）:
     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --username "example_user" \
       --discriminator 0 \
       --out json \
       --out-dir outputs
     ```
   - チャンネルを限定:
     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --user-id <USER_ID> \
       --channels <CHANNEL_ID> <CHANNEL_ID2>
     ```
   - フォーラムチャンネル（投稿スレッド含む）を対象にする:

     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --channels <FORUM_CHANNEL_ID> \# Forum チャンネルID
       --after 2025-01-01 \
       --before 2025-02-01 \
       --tz Asia/Tokyo \
       --out json \
       --out-dir outputs
     ```

     フォーラム配下は「すべてスレッド」のため、`--no-threads` を付けると取得されません。

   - スレッド ID を直接指定して抽出:

     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --channels <THREAD_ID> \# Thread（投稿）ID
       --after 2025-01-01 \
       --before 2025-02-01 \
       --out json \
       --out-dir outputs
     ```

   - ログと進捗を詳細表示（100 件ごとに進捗）:

     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --user-id <USER_ID> \
       --after 2025-01-01 --before 2025-02-01 \
       --log-level DEBUG \
       --progress-every 100
     ```

   - タイムゾーンを指定（JST で 1 日を厳密に指定したい場合）:

     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --user-id <USER_ID> \
       --after 2025-01-31 --before 2025-02-02 \
       --tz Asia/Tokyo
     ```

   - チャンネル一覧の確認（可視性/権限チェックに）:

     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --list-channels \
       --log-level INFO
     ```

   - 著者別件数の統計を出力（スコープ確認に）:
     ```bash
     python -m app.extract \
       --guild <GUILD_ID> \
       --channels <CHANNEL_ID> \
       --after 2025-01-01 --before 2025-02-01 \
       --tz Asia/Tokyo \
       --stats \
       --out-dir outputs
     ```

5. 出力
   - `outputs/messages.csv`, `outputs/messages.json` に保存
   - 各レコード: timestamp, guild_id, channel_id, channel_name, message_id, author_id, content, attachments[], jump_url

## 制約・注意

- 削除済みメッセージや一部のエフェメラルメッセージは取得できません。
- アーカイブ済みスレッドは API でフェッチできますが、件数多い場合は時間が掛かります。
- レート制限により長時間実行される場合があります。必要に応じてチャンネルや期間を絞ってください。
- フォーラムチャンネルは「投稿＝スレッド」構造です。`--no-threads` を付けるとフォーラム配下は取得されません。
- `--before` は「その瞬間より前（排他的）」です。1 日を丸ごと含めたい場合は、翌日の 0 時を `--before` に指定してください。
- タイムゾーン未指定の日時は UTC として扱われます。ローカル日付で絞りたい場合は `--tz` を指定してください。

## セキュリティ

- Bot トークンは絶対に公開しないでください。漏えいが疑われる場合は Developer Portal で即座にローテーションしてください。

## 開発

- ローカルのユニットテストはネットワークアクセスなしで動くよう、フォーマッタ/変換処理を中心にテストしています。
  ```bash
  pytest -q
  ```

## 今後の拡張

- 限定ロールのみ閲覧できるチャンネルの自動検出と権限レポート
- 1 回目の走査結果をキャッシュする差分モード
- BigQuery/Parquet 出力
