# Patreon (`sites/patreon/`)

## 症状（背景・要件）
- CrossPost Studio から Patreon（`patreon.com`）へイラスト投稿を行いたい。

## 原因・仕様調査で判明した事実
- Patreon API v2 にはキャンペーンやメンバー情報の取得（`GET`）はあるが、**新規投稿や画像アップロードを行う公式パブリックAPIは存在しない**。
- Web 投稿画面は `https://www.patreon.com/posts/new`（Image 投稿、タイトル、本文、Audience: `Public` / `Free members` / `Paid members`、タグ最大50個×25文字）。

## 解決策
- `sites/patreon/` プラグインを **拡張ブラウザ方式 (`ext_browser`)** として追加（`manifest.json`, `filler.json`, `plugin.py`, `test_plugin.py`）。
- 既定の公開範囲（`audience`）は **`Public`**、`auto_submit` 既定値は `true`（全自動公開）。

## 試験結果・未確認事項
- 単体モックテスト（`test_patreon_dry_run_and_ext_mock`）・コア門番検査・契約テスト（6サイト同梱テスト）合格。
- 実機投稿テスト完了：`指パッチン、首ぱっつん`（`001.jpg`, Audience: `Public`）を自動入力から公開ボタンクリック（`status: published`）まで一発で完了することを確認。
- 初回テストで下部 Attachments 欄の `input[type="file"]` へ誤投入された事象を受け、`filler.json`（v0.1.2）で `Image` 形式ボタン押下（`optional: false`）＋ `input[type="file"][accept*="image" i]` 限定へ修正し、画像投稿として公開されることを確認済み。
