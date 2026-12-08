# Bluesky プラグイン仕様・リファレンス

- プラグイン場所: `creative_tools/crosspost_studio/sites/bluesky/`（`manifest.json`, `plugin.py`, `test_plugin.py`）
- 認証: ハンドル + アプリパスワード（AT Protocol `com.atproto.server.createSession`）。

## 投稿方式
- AT Protocol 公式 API（`com.atproto.repo.uploadBlob` + `com.atproto.repo.createRecord`）。

## 気をつける点・ハマりどころ
- **画像サイズ制限**: 静止画最大 4 枚、1枚あたり約 1MB 未満（`950KB` 目安）へ `ctx.compress_image` で自動 JPEG 圧縮してからアップロード。
- **本文制限**: 300 文字制限。ハッシュタグや URL は `facet`（バイトオフセットベース）を自動計算して付与する必要がある。
