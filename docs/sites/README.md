# CrossPost Studio サイト別リファレンス（方式・注意点・変更履歴）

今後各サイト側の仕様変更や UI 変更が起きた際に、**どの方式で投稿していて、どこにハマりどころ・注意点があるか**をすぐ引き出せるようにするための索引です。

## サイト一覧（6サイト）

| サイト | ID | 既定の投稿方式 | 重要ポイント・注意点 | 詳細ドキュメント |
|---|---|---|---|---|
| **Pixiv** | `pixiv` | `cookie_api`（`ext_browser` も選択可） | タグ0個で弾かれるため未指定時は `イラスト` を自動補完。裏API通信のためブラウザタブは開かない | [pixiv.md](pixiv.md) |
| **Bluesky** | `bluesky` | AT Protocol 公式API | アプリパスワード認証。画像4枚まで、1枚約1MB未満へ自動JPEG圧縮、本文300文字・facet自動付与 | [bluesky.md](bluesky.md) |
| **Cara** | `cara` | `ext_browser`（`cookie_api` は403回避用で非既定） | Cloudflare 403 回避のため拡張ブラウザ方式。投稿モーダル事前クリック (`preSteps`)＋公開ボタン最大25秒待機 | [cara.md](cara.md) |
| **Pinterest** | `pinterest` | `ext_browser`（`official_api` も選択可） | ボード未指定時は先頭ボードを自動選択 (`fallbackFirst`)＋公開ボタン最大25秒待機 | [pinterest.md](pinterest.md) |
| **ニコニコ静画** | `niconico_seiga` | `ext_browser`（公式投稿APIなし） | カテゴリ `<select id="category">` を `original`（創作・オリジナル）固定。送信は `a.btn.submit`＋遷移前の応答返却 (`clickAfterResponse`) | [niconico_seiga.md](niconico_seiga.md) |
| **Patreon** | `patreon` | `ext_browser`（公式投稿APIなし） | 下部 Attachments 欄への誤爆を防ぐため `Image` ボタン押下必須＋`accept*="image"` 専用入力指定。既定公開範囲 `Public` | [patreon.md](patreon.md) |

## 将来の追加候補（バックログ）
- ピカル（Picarto） / ArtStation / Reddit / Tapas / Ko-fi
