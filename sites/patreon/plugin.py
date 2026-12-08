from pathlib import Path
from typing import Any, Dict, List
import mimetypes

from core.plugin_spec import PluginContext, SitePlugin


class PatreonPlugin(SitePlugin):
    """Patreon（patreon.com）投稿プラグイン（拡張ブラウザ方式）"""

    MAX_FILE_MB = 200.0
    MAX_TAGS = 50
    MAX_TAG_LEN = 25

    def login_needs(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        if ctx.ext_connected:
            return {
                "ready": True,
                "state": "ready",
                "need": None,
                "how": None,
                "message": "Chrome拡張接続中（ブラウザ投稿OK）",
            }
        return {
            "ready": False,
            "state": "incomplete",
            "need": "extension",
            "how": "extension",
            "message": "Chrome拡張が未接続です（Chromeを開くと自動接続）",
        }

    async def save_auth(
        self,
        creds: Dict[str, Any],
        payload: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        if "cookies" in payload and isinstance(payload["cookies"], list):
            return {"cookies": payload["cookies"]}
        cookies = ctx.parse_cookies(
            payload.get("cookie_data", ""),
            default_domain=".patreon.com",
        )
        if not cookies:
            raise ValueError("PatreonのCookieを解析できませんでした。")
        return {"cookies": cookies}

    async def healthcheck(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        if ctx.ext_connected:
            return {
                "logged_in": True,
                "account": "拡張ブラウザ方式",
                "message": "ChromeでPatreon（patreon.com）にログイン済みなら投稿できます",
            }
        return {
            "logged_in": False,
            "account": None,
            "message": "Chrome拡張が未接続です（Chromeを起動してください）",
        }

    async def post(
        self,
        creds: Dict[str, Any],
        media_bundle: Dict[str, Any],
        meta: Dict[str, Any],
        dry_run: bool,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        opts = meta.get("site_options", {})

        target = None
        images = media_bundle.get("images") or []
        if images:
            target = images[0]
        elif media_bundle.get("gif"):
            target = media_bundle.get("gif")
        if not target:
            raise ValueError("Patreon投稿用の画像（JPEG/PNG/GIF）がありません。")

        target_path = Path(target)
        if not target_path.exists():
            raise FileNotFoundError(f"画像が存在しません: {target_path}")

        file_size_mb = target_path.stat().st_size / (1024 * 1024)
        if file_size_mb > self.MAX_FILE_MB:
            raise ValueError(
                f"Patreonプラグインの上限({self.MAX_FILE_MB:.0f}MB)を超えています: {file_size_mb:.2f}MB"
            )

        if not ctx.ext or not ctx.ext.is_connected():
            raise RuntimeError("Chrome拡張機能が接続されていません。Chromeを起動し拡張機能を有効にしてください。")

        title = (meta.get("title") or target_path.stem or "Untitled").strip()[:120]
        body = (meta.get("caption") or "").strip()[:5000]
        raw_tags: List[str] = [
            str(t).strip().lstrip("#")[: self.MAX_TAG_LEN]
            for t in (meta.get("tags") or [])
            if str(t).strip()
        ][: self.MAX_TAGS]
        if raw_tags:
            tag_line = " ".join(f"#{t}" for t in raw_tags)
            body = f"{body}\n\n{tag_line}".strip() if body else tag_line

        audience = str(opts.get("audience") or "Public").strip() or "Public"
        auto_submit = bool(opts.get("auto_submit", False))
        mode_label = "全自動公開" if auto_submit else "半自動（入力後に手動確認）"

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": (
                    f"【Dry-run成功】Chrome拡張ブラウザ方式で準備OK "
                    f"({target_path.name}, {file_size_mb:.2f}MB, Audience: {audience}, {mode_label})"
                ),
                "url": None,
            }

        job_id = meta.get("job_id")
        if not job_id:
            raise RuntimeError("job_id が指定されていません。")

        mime = mimetypes.guess_type(target_path.name)[0] or "image/png"
        recipe = ctx.read_json("filler.json")
        media_url = ctx.local_media_url(job_id, target_path.name)
        ext_res = await ctx.ext.execute_task(
            "run_filler_recipe",
            {
                "recipe": recipe,
                "media_url": media_url,
                "file_name": target_path.name,
                "mime_type": mime,
                "fields": {
                    "title": title,
                    "body": body,
                    "audience": audience,
                },
                "auto_submit": auto_submit,
            },
            timeout=float(self.manifest.get("timeouts", {}).get("postMs", 120000)) / 1000.0,
        )
        return {
            "success": True,
            "dry_run": False,
            "url": None,
            "message": ext_res.get("message") or "Patreon 投稿画面への入力を完了しました。",
            "ext_result": ext_res,
        }


PLUGIN_CLASS = PatreonPlugin
