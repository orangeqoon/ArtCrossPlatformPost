# 【完全引き継ぎ書】CrossPost Studio（動画・アニメ一括投稿自動化ツール）

本書は、別AI（Claude, ChatGPT, 別チャット等）へそのままコピー＆ペーストして即座に並行開発・タスク継続を行うための統合仕様書兼引き継ぎ資料です。

---

## 1. プロジェクト目的と基本設計思想

- **目的**: 自身で制作したアニメーション・動画（MP4/MOV）を、各プラットフォームの仕様に合わせて自動変換（Pixivうごイラ/GIF、Cara向けGIF、Patreon用MP4等）し、作品インタビューから生成した多言語キャプション・タグとともに一括投稿するツール。
- **アーキテクチャの結論 (PostyBirb方式の採用)**:
  - 壊れやすく重いブラウザ自動操作（Playwright/Selenium）を廃止。
  - **「普段のChromeのログインセッション（Cookie）を利用し、各サイトの内部HTTP API（multipart POST）を直接叩く方式」** を採用。
  - 1〜2秒の高速送信、バックグラウンド完結、UI変更への耐性を両立。
- **動作環境**:
  - Windows 11 / Python 3.12 (`c:\scripts\.venv\Scripts\python.exe`)
  - ローカルWebサーバー: FastAPI + Uvicorn (ポート `19890`, URL: `http://127.0.0.1:19890`)

---

## 2. ディレクトリ構成と役割一覧

### ① メインプロジェクト: `c:\scripts\crosspost_studio\`
```text
c:\scripts\crosspost_studio\
├── start.bat             # ダブルクリックでサーバー起動
├── main.py               # Uvicorn起動エントリーポイント
├── server.py             # FastAPIバックエンドAPI全般
├── config.py             # パス設定、解像度/容量上限等の定数定義
├── cookies_store.json    # 同期・手動入力されたCookieの保存先（自動生成）
├── diagnose.py           # CookieとPixiv/Caraログイン成否のCLI診断ツール
├── check_cookies.py      # Cookie保持簡易確認スクリプト
│
├── core/
│   ├── converter.py      # FFmpegを用いた動画解析 & 2-Passパレット高画質ループGIF生成
│   ├── ai_interview.py   # 作品属性からPixiv/Cara/Patreon/SNS向けキャプション一括生成
│   └── browser_manager.py# Cookieのロード・更新・Playwrightプロファイル管理
│
├── sites/
│   ├── base.py           # クライアント基底クラス
│   ├── pixiv.py          # Pixiv内部API（CSRF取得 ➔ /ajax/work/create/illustration 直接POST）
│   └── cara.py           # Cara内部API（下書き ➔ S3一時URL ➔ バイナリPUT ➔ 紐付け ➔ 公開）
│
└── web/
    ├── index.html        # Tailwind CSSダークテーマのWeb GUI
    └── static/           # 生成GIFのサムネイル・プレビュー配信
```

### ② Chromeセッション同期拡張機能: `c:\scripts\crosspost_extension\` (v1.2.0)
```text
c:\scripts\crosspost_extension\
├── manifest.json         # Manifest V3 (Version 1.2.0)
├── popup.html            # ワンクリック同期ポップアップ
├── popup.js              # Cookie抽出 ➔ http://127.0.0.1:19890/api/auth/sync へPOST
├── background.js         # ドメイン訪問・Cookie変更検知の自動同期
├── auto_sync.js          # Pixiv/Cara表示時に同期をトリガーするContent Script
└── icons/                # 16, 48, 128px アイコン
```

---

## 3. 認証・セッション連携の仕様（2系統完備）

拡張機能だけに依存せず、トラブル時にも即時突破できるよう**デュアル方式**で実装されています。

### 方式A: Web UIでの直接手動貼り付け（最速・確実・推奨）
- **エンドポイント**: `POST /api/auth/manual`
- **入力許容フォーマット**:
  1. `PHPSESSID` の生の値（例: `12345678_abcdef...`）
  2. HTTPリクエストヘッダーの `Cookie:` 文字列全体（`key=val; key2=val...`）
  3. DevTools / EditThisCookie等のエクスポートJSON形式
- **動作**: サーバー側で自動パースして `cookies_store.json` に特定サイトのみマージ保存。即時にログイン検証API（Pixiv: `/ajax/user/self/status`, Cara: `/settings`）を叩き、ユーザー名付きで成功判定を返す。

### 方式B: Chrome拡張機能による自動同期
- **エンドポイント**: `POST /api/auth/sync`
- Chromeの `chrome://extensions/` に `c:\scripts\crosspost_extension` を読み込み、「今すぐCookieを同期する」を押すとポート19890に送信。

---

## 4. 各機能の内部API仕様・ロジック

### ① メディア変換 (`core/converter.py`)
- **FFmpeg 2-Pass Palette法**:
  - `palettegen` で動画から256色の最適パレットを抽出 ➔ `paletteuse` で高品質ディザリング適用。
  - Pixiv上限（16MB）および Cara上限（10MB）を厳格にガード（オーバー時は自動的にスケール縮小してリトライ）。

### ② Pixiv内部APIクライアント (`sites/pixiv.py`)
1. `GET https://www.pixiv.net/illustration/create` にCookieを付けてリクエスト。
2. HTML内の `__NEXT_DATA__` または `pixiv.context.token` から **CSRFトークン** を抽出。
3. `POST https://www.pixiv.net/ajax/work/create/illustration` にマルチパート（画像バイナリ、タイトル、キャプション、タグ、年齢制限、オリジナルフラグ、CSRFトークン）を直接送信。
4. Dry-runフラグがTrueの場合はCSRF取得とログイン確認まで行い、実際の投稿をスキップ。

### ③ Cara内部APIクライアント (`sites/cara.py`)
1. `POST https://cara.app/api/posts` で下書き（テキスト＋ハッシュタグ）を作成。
2. `POST https://cara.app/api/s3-upload` でアップロード用Presigned S3 URLを取得。
3. S3 URLに対して `PUT` で画像バイナリを直接アップロード。
4. `POST https://cara.app/api/posts/{id}/media` でアップロード画像を投稿に紐付け。
5. `POST https://cara.app/api/posts/{id}/publish` で投稿を公開。

---

## 5. 現在の到達ステータスと検証済み事項

- [x] FastAPIサーバー基盤、Web GUI、APIルート構築完了
- [x] FFmpeg 2-PassパレットGIF変換ロジック実装完了
- [x] Pixiv / Cara 内部APIクライアント実装完了（Dry-run対応）
- [x] AIインタビュー形式キャプション自動生成ロジック実装完了
- [x] **Web UIへのCookie直接貼り付け（PHPSESSIDコピペ）＆即時ログイン検証API実装完了**
- [x] **拡張機能 v1.2.0 バージョンアップ & サーバー接続エラー時ガイド対応完了**
- [x] サーバー構文チェック・ASGITransportでの手動Cookie登録テスト・マージ保存テスト完了

---

## 6. 次のアクション・今後のタスク候補

他のAIと進める際、以下のタスクからすぐに着手できます：

1. **実環境での投稿テスト（Dry-run ➔ 実投稿）**:
   - `start.bat` でサーバー起動 ➔ Web UIからPixivの `PHPSESSID` を入力してログイン検証。
   - サンプル動画（MP4）をアップロードしてGIF変換を実行。
   - 「Dry-run（テスト投稿モード）」をONにしてPixiv/Caraへの疑似投稿テストを実行。
   - 問題なければ本番投稿を実施し、生成された投稿URLを確認。
2. **Pixiv うごイラzip対応の追加（オプション）**:
   - 現在はGIF（最大16MB）で投稿。
   - 長尺アニメ向けに `ugoira_zip + frames_delay_metadata` を生成してPixivうごイラ専用エンドポイントにPOSTする機能の追加。
3. **新規プラットフォームの追加**:
   - Patreon（動画・記事API）、Bluesky、X (Twitter)、Instagram連携の拡張。
4. **投稿履歴・ジョブの永続化**:
   - 現在メモリ内辞書（`jobs_db`）で保持しているジョブ情報をSQLite / JSONファイルに保存し、サーバー再起動後も履歴を閲覧できるように改善。
