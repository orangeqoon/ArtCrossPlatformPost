# Pixiv プラグイン仕様・リファレンス

- プラグイン場所: `creative_tools/crosspost_studio/sites/pixiv/`（`manifest.json`, `plugin.py`, `filler.json`, `test_plugin.py`）
- 認証: `PHPSESSID` 等の Cookie（`state/tokens/crosspost_credentials.json`）。Chrome拡張自動同期またはWeb画面から直接貼り付け。

## 投稿方式
1. **`cookie_api`（既定）**
   - `/illustration/create` から CSRF トークン (`tt` / `token`) 取得 → `init` 確認 → `POST /ajax/work/create/illustration` → `progress` ポーリング。
   - サーバーから直接通信するため **Chrome のタブは開かない**（正常動作）。
2. **`ext_browser`（選択式）**
   - `https://www.pixiv.net/illustration/create` を Chrome で開き `filler.json` で入力・投稿する方式も同梱。

## 気をつける点・ハマりどころ
- **タグ0個エラー**: Pixiv API はタグが0個だと投稿を拒否するため、`tags` が空のときは既定タグ **`["イラスト"]`** を自動補完する仕様にしている（`plugin.py`）。
- **制限**: 静止画 1〜200 枚、1枚 32MB まで、タイトル 32 文字、タグ 10 個。

## 変更・検証履歴
- **2026-12-08**: 0タグ時の自動補完 (`"イラスト"`) と `ext_browser` 方式を追加し、実機投稿で公開成功を確認（例: `https://www.pixiv.net/artworks/152993018`）。
