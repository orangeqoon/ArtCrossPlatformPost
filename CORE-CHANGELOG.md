# CrossPost Studio Core Changelog

`config.py` および `core/*.py`（最小構成の核・全6ファイル＋設定）は原則不変です。
やむを得ず変更する場合は、変更理由と `check_core_guard.py` の結果をここに記録します。

## 2026-12-08: 3単位不変コア確立
- `config.py` + `core/{plugin_spec,credentials,converter,ext_bridge,registry,runner}.py` の 6 ファイル構成へ純粋化。
- `PluginContext (ctx)` を導入し、サイトプラグインからの `config` / `core.*` 直 import を 0 件に制限。
- `check_core_guard.py` によるサイト名ゼロ検査・天井ラチェット（`MAX_CORE_FILES = 6`, `MAX_CORE_LINES = 850`）を導入。
