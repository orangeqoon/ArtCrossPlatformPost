# ニコニコ静画 (`sites/niconico_seiga/`)

## 症状（背景・要件）
- CrossPost Studio からニコニコ静画（`seiga.nicovideo.jp`）へイラスト投稿を行いたい。

## 原因・仕様調査で判明した事実
- ニコニコ静画には**イラスト投稿用の公式パブリックAPIが存在しない**。
- 公式のイラスト投稿画面 URL は `https://seiga.nicovideo.jp/illust/create`（`https://seiga.nicovideo.jp/illust/` の「投稿する / イラストを投稿する」導線）。
- 投稿仕様（公式ヘルプ確認済み）：
  - ファイル形式: PNG / JPEG / GIF、最大 **10MB**
  - タイトル: 全半角問わず **48文字** まで
  - 説明文: 全半角問わず **1000文字** まで
  - タグ: 最大 **10個**、1つにつき **20文字** まで
  - 2025年1月29日に「ニコニコ春画」および「R-15」カテゴリは終了済み。

## 解決策
- `sites/niconico_seiga/` プラグインを **拡張ブラウザ方式 (`ext_browser`)** として追加（`manifest.json`, `filler.json`, `plugin.py`, `test_plugin.py`）。
- 必須項目のカテゴリを必ず「創作・オリジナル」で自動選択するよう `filler.json` に `select_option` ステップを追加し、`generic_filler.js` (v1.7.1) に `<select>` / ラジオ / ラベル両対応の `select_option` を実装。
- `auto_submit` 既定値は `false`（入力後に手動確認）。

## 試験結果・未確認事項
- 単体モックテスト・コア門番検査・契約テスト（5サイト同梱テスト）合格。
- 実機投稿テスト完了：`指パッチン、首ぱっつん`（`001.jpg`, カテゴリ「創作・オリジナル」）が `https://seiga.nicovideo.jp/seiga/im11910567` として正常に公開されることを確認。
- 実機で判明した `a.btn.submit`（「投稿規約に同意して投稿する」）による画面遷移時の応答チャンネル切断を、`generic_filler.js` v1.7.2 の `clickAfterResponse: true` 対応で解消済み。
