# Pinterest プラグイン仕様・リファレンス

- プラグイン場所: `creative_tools/crosspost_studio/sites/pinterest/`（`manifest.json`, `plugin.py`, `filler.json`, `test_plugin.py`）

## 投稿方式（2ドライバー切り替え対応）
1. **`ext_browser`（既定・審査不要）**
   - Chrome 拡張機能 (`crosspost_extension`) で `https://www.pinterest.com/pin-creation-tool/` を開き、MP4動画/画像・タイトル・説明文・リンク・ボード名を自動入力して公開する。
   - Mixed Content 回避のため、拡張の Service Worker がローカルサーバーから画像を取得し 4MB チャンクで Content Script (`generic_filler.js`) へ渡して `DataTransfer` 添付する。
2. **`official_api`（Pinterest 公式 API v5）**
   - `https://api.pinterest.com/v5/` を使用（`access_token` または `app_id` / `app_secret` OAuth2）。
   - 動画は `POST /v5/media` → S3 → 完了待ち → `POST /v5/pins`（上限2GB）、静止画/GIF は Base64 で `POST /v5/pins`（上限20MB）。

## 気をつける点・ハマりどころ
- **ボード未指定時の公開失敗対策**: ボードが選ばれていないと公開ボタンが有効にならないため、`filler.json` の `select_dropdown_text` に `fallbackFirst: true` を設定し、未指定時は先頭ボードを自動選択するようにしている。
- **アップロード直後のボタン無効化**: メディア処理中は公開ボタンが無効になるため、`generic_filler.js` で最大 25 秒ポーリング待機して有効化後にクリックする。
- **`official_api` の審査制限**: 新規アプリは初期状態で Trial Access（自分のみ閲覧可）となるため、一般公開には Standard Access 審査が必要。

## 変更・検証履歴
- **2026-12-08**: `auto_submit` 既定値を `true` 化し、`fallbackFirst` ボード自動選択と最大 25 秒の公開ボタン待機を追加。
