# CrossPost Studio

**「創作に集中し、公開作業は1画面・ワンクリックで完結させる」**
クリエイター向けのローカル完結型・マルチサイト同時投稿スタジオ（＋汎用Chrome拡張機能）です。

---

## このプログラムがやろうとしていること

イラストやGIFアニメーションを制作したあと、Pixiv・Bluesky・Cara・Pinterest・ニコニコ静画・Patreon といった複数のプラットフォームへ投稿するには、毎回次のような手間が発生します。

* サイトごとに異なる **画像容量・枚数・文字数・タグ数** の制限（例：Blueskyの1MB制限、ニコニコ静画の48文字タイトル・カテゴリ必須、Pixivの0タグ不可など）
* 公式APIが存在しないサイトや、Cloudflare 等で外部スクリプトからの直投稿が遮断されるサイトへの手作業アップロード
* サイトごとのキャプション（日本語向け／英語コミュニティ向け／ハッシュタグ形式）の書き分け

**CrossPost Studio** は、これらを **自分のPC上で動くローカルWebスタジオ（`http://127.0.0.1:19890`）＋ 汎用Chrome拡張機能** で吸収し、メディア変換・キャプション準備・Dry-run検証・一括投稿までを一気通貫で自動化します。

---

## 設計理念（Philosophy）

CrossPost Studio は、以下の5つの設計理念に基づいて構築されています。

### 1. 最小3単位コア・ゼロ結合（Pure Core / Zero Site Knowledge）
コアモジュール（`config.py` および `core/` 配下の6ファイル）には、**特定のサイト名やサイト固有の変換ロジックを一切書かない**という厳格な制約（`check_core_guard.py` による自動検査）を設けています。
すべてのサイト対応は `sites/<site_id>/` フォルダ内の **自己完結プラグイン**（`manifest.json` + `plugin.py` + 必要に応じた `filler.json`）として分離されており、**「プラグインが0個でも起動する」「1つ抜いても残りが正常に動く」「サーバーを止めずに単体ホットリロードできる」** 耐障害性と拡張性を実現しています。

### 2. 「API原理主義」に陥らないハイブリッド投稿（API × 拡張ブラウザ）
すべてのサイトに公式APIがあるわけではありません。また、APIがあっても審査や制限が厳しいケースや、非公式APIの仕様変更・規制リスクを伴うケースがあります。
そのため本プロジェクトでは、**1つの方式に固執せず、サイトごとに最適なドライバーを選べる設計**を採っています。
* **公式API / Cookie API 方式**: 高速・安定・バックグラウンド完結できるサイト向け（Bluesky, Pixiv等）
* **汎用拡張ブラウザ方式（`ext_browser`）**: 公式投稿APIが存在しないサイトや Cloudflare でブロックされるサイト向け（Cara, Pinterest, ニコニコ静画, Patreon等）。**普段使っている Chrome のログインセッションをそのまま活用**し、ローカルサーバーと WebSocket で連携して公式フォームを自動操作します。

### 3. Chrome拡張側にも「サイト名ゼロ」の宣言的レシピ駆動
Chrome拡張機能（`crosspost_extension`）側にもサイト固有のハードコードを置きません。
拡張機能内の `generic_filler.js` は、サーバー側の各プラグイン（`filler.json`）から渡される **宣言的JSONレシピ**（`preSteps` / `fileInput` / `steps` / `select_option` / `submit`）を解釈して実行する汎用エンジンです。
これにより、対象サイトのUIが変わっても拡張機能を作り直す必要がなく、プラグイン側の `filler.json` を調整してホットリロードするだけで即座に追従できます。

### 4. ユーザー主権とローカル完結（Local-First & Safe Control）
* 作品画像・認証情報（Cookie / トークン）・投稿処理はすべてユーザーのローカル環境内で完結し、外部の中継サーバーへ送信しません。
* いきなり本番投稿して事故を起こさないよう、**テストモード（`dry_run`）** と **半自動／全自動（`auto_submit`）** の切り替えを全プラグインで統一サポートしています。まずは半自動で入力結果を確認し、問題ないことを確認してから全自動公開へ切り替えられる段階的な安全設計です。

### 5. サイト固有知の資産化（Living Site Reference）
Webサービスは仕様やDOM構造が日々変化します。一度直したハマりポイントが失われないよう、サイトごとの投稿方式・制限・注意点・過去の不具合と対策を `docs/sites/<site>.md` に蓄積し、将来の修正時にすぐ引き出せるリファレンスとして残す運用を重視しています。

---

## 対応サイト一覧（同梱プラグイン）

| サイト | 既定方式 | 主な特徴・自動対策 |
|---|---|---|
| **Pixiv** | `cookie_api`（`ext_browser` 併用可） | 0タグ時の自動補完（`"イラスト"`）、CSRFトークン自動取得 |
| **Bluesky** | AT Protocol 公式API | 最大4枚・1MB未満への自動JPEG圧縮、300文字・facet自動付与 |
| **Cara** | `ext_browser` | Cloudflare 403回避、`preSteps` による投稿モーダル展開、25秒ボタン待機 |
| **Pinterest** | `ext_browser`（`official_api` 併用可） | ボード未指定時の先頭自動選択、MP4/画像/GIF対応、25秒ボタン待機 |
| **ニコニコ静画** | `ext_browser` | カテゴリ「創作・オリジナル」固定、`a.btn.submit` 遷移前の安全応答 |
| **Patreon** | `ext_browser` | 添付ファイル誤爆を防ぐ `Image` モード＋`accept*="image"` 専用指定、既定 `Public` |

---

## ディレクトリ構成

```text
crosspost_studio/
├── config.py                # 定数・パス設定
├── server.py                # FastAPI サーバー & Web UI 配信 & 拡張WS窓口
├── caption_ai.py            # manifest.captionSpec 駆動のキャプション整形
├── check_core_guard.py      # コア純粋性チェッカー（サイト名混入・行数制限検査）
├── core/                    # 最小3単位コア（plugin_spec / credentials / converter / ext_bridge / registry / runner）
├── sites/<site_id>/         # 1サイト＝1フォルダ自己完結プラグイン（manifest.json / plugin.py / filler.json / test_plugin.py）
├── web/index.html           # スタジオ Web UI
├── docs/sites/              # サイト別リファレンス（方式・注意点・変更履歴）
└── tests/                   # コア契約＆全同梱プラグインテスト
```

※ Chrome 拡張機能本体は `extension/`（親リポジトリでは `browser_extensions/crosspost_extension/`）に同梱されています。

---

## クイックスタート（ローカル起動）

1. **依存パッケージの導入**（Python 3.10+）
   ```bash
   pip install fastapi uvicorn httpx pillow
   ```
2. **サーバー起動**
   ```bash
   python server.py
   ```
   ブラウザで `http://127.0.0.1:19890` を開きます。
3. **Chrome 拡張機能の導入（`ext_browser` 方式を使う場合）**
   - Chrome で `chrome://extensions/` を開き、「デベロッパーモード」を ON にします。
   - 「パッケージ化されていない拡張機能を読み込む」から `extension/` フォルダを選択します。
   - 普段使いの Chrome で各対象サイトにログインしておくと、スタジオ側と自動連携します。

## テスト・コア検査

```bash
# コア純粋性チェック（サイト名ハードコード・ファイル数/行数検査）
python check_core_guard.py

# コア契約・0プラグイン起動・1つ抜き・全同梱プラグインテスト
python tests/test_core_and_contracts.py
```
