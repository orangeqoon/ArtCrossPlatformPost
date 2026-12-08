# Cara プラグイン仕様・リファレンス

- プラグイン場所: `creative_tools/crosspost_studio/sites/cara/`（`manifest.json`, `plugin.py`, `filler.json`, `test_plugin.py`）

## 投稿方式
1. **`ext_browser`（既定・推奨）**
   - Chrome 拡張機能 (`crosspost_extension`) と `generic_filler.js` で `https://cara.app/home` を開き、`preSteps` で投稿モーダルを開いた上で画像・キャプションを入力し、`auto_submit: true`（既定）で自動投稿する。
2. **`cookie_api`（非既定）**
   - Python (`httpx`) からの直接 API 送信は Cloudflare により **HTTP 403** でブロックされるため非推奨（環境依存の予備として保持）。

## 気をつける点・ハマりどころ
- **Cloudflare ブロック**: Cookie 自体（`__Secure-next-auth.session-token` 等）は正常でも、Python からの TLS フィンガープリントが弾かれる。
- **投稿モーダルの事前クリック (`preSteps`)**: `cara.app/home` を開いた直後は `input[type="file"]` が存在しないため、`New Post` / `Create` / `+` ボタンをクリックしてモーダルを開く必要がある。
- **アップロード直後のボタン無効化**: 画像/GIF 添付直後は `Post` ボタンが一時的に `disabled` になるため、`generic_filler.js` で最大 25 秒ポーリング待機して有効化後にクリックする。
- **制限**: GIF / 画像 10MB まで（1枚）。

## 変更・検証履歴
- **2026-12-08**: `cookie_api` 403 回避のため `ext_browser` を既定化し、`preSteps` と `auto_submit: true`（最大25秒待機）を追加。
