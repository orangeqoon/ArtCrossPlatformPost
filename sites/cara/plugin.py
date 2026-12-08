import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
import mimetypes
import httpx

from core.plugin_spec import PluginContext, SitePlugin

logger = logging.getLogger("crosspost")


class CaraAPIClient:
    """Cara 内部 API クライアント"""

    BASE_URL = "https://cara.app"

    def __init__(self, cookies: List[Dict[str, Any]]):
        self.cookies = cookies
        self.cookie_str = "; ".join([f"{c['name']}={c['value']}" for c in cookies])
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            "Referer": "https://cara.app/home",
            "Origin": self.BASE_URL,
            "Cookie": self.cookie_str,
            "Accept": "application/json, text/plain, */*",
        }

    async def check_login(self, client: httpx.AsyncClient) -> bool:
        try:
            res = await client.get(
                f"{self.BASE_URL}/settings",
                headers=self.headers,
                follow_redirects=False,
            )
            return res.status_code == 200
        except Exception:
            return False

    async def post_artwork(
        self,
        client: httpx.AsyncClient,
        image_path: Path,
        caption: str,
        tags: List[str],
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        if not image_path.exists():
            raise FileNotFoundError(f"画像が存在しません: {image_path}")

        file_size_mb = image_path.stat().st_size / (1024 * 1024)
        if file_size_mb > 10.0:
            raise ValueError(f"CaraのGIF/画像上限(10MB)を超えています: {file_size_mb:.2f}MB")

        ext = image_path.suffix.lower()
        mime_type = "image/gif" if ext == ".gif" else ("image/png" if ext == ".png" else "image/jpeg")

        full_caption = caption or ""
        if tags:
            tag_str = " ".join([f"#{t.lstrip('#')}" for t in tags if t.strip()])
            if tag_str:
                full_caption = f"{full_caption}\n\n{tag_str}".strip()

        is_logged_in = await self.check_login(client)
        if not is_logged_in:
            raise RuntimeError("Caraに未ログインです。Cookieを再設定してください。")

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": f"【Dry-run成功】Caraログイン検証OK。投稿はスキップされました（{image_path.name}, {file_size_mb:.2f}MB）",
                "url": None,
            }

        draft_res = await client.post(
            f"{self.BASE_URL}/api/posts",
            headers=self.headers,
            json={"text": full_caption},
        )
        if draft_res.status_code not in (200, 201):
            raise RuntimeError(f"Cara下書き作成失敗: {draft_res.text}")

        post_data = draft_res.json()
        post_id = post_data.get("id") or post_data.get("postId")

        upload_req_res = await client.post(
            f"{self.BASE_URL}/api/s3-upload",
            headers=self.headers,
            json={"filename": image_path.name, "contentType": mime_type},
        )
        if upload_req_res.status_code not in (200, 201):
            raise RuntimeError(f"Cara S3 URL取得失敗: {upload_req_res.text}")

        upload_info = upload_req_res.json()
        s3_url = upload_info.get("url") or upload_info.get("uploadUrl")

        s3_res = await client.put(
            s3_url,
            content=image_path.read_bytes(),
            headers={"Content-Type": mime_type},
        )
        if s3_res.status_code not in (200, 204):
            raise RuntimeError(f"Cara S3への画像送信失敗: HTTP {s3_res.status_code}")

        media_id = upload_info.get("mediaId") or upload_info.get("key")
        await client.post(
            f"{self.BASE_URL}/api/posts/{post_id}/media",
            headers=self.headers,
            json={"mediaId": media_id},
        )

        pub_res = await client.post(
            f"{self.BASE_URL}/api/posts/{post_id}/publish",
            headers=self.headers,
        )
        if pub_res.status_code not in (200, 204):
            raise RuntimeError(f"Cara公開処理失敗: {pub_res.text}")

        post_url = f"https://cara.app/post/{post_id}"
        return {
            "success": True,
            "dry_run": False,
            "url": post_url,
            "message": f"Caraへの投稿が完了しました: {post_url}",
        }


class CaraPlugin(SitePlugin):
    """Cara サイトプラグイン"""

    def login_needs(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        if self.get_active_driver(creds) == "ext_browser":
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

        cookies = creds.get("cookies") or []
        if not cookies:
            return {
                "ready": False,
                "state": "missing",
                "need": "cookies",
                "how": "extension_or_paste",
                "message": "CaraのCookieが未設定です。",
            }
        return {
            "ready": True,
            "state": "ready",
            "need": None,
            "how": None,
            "message": f"Cookie保持中 ({len(cookies)}件)",
        }

    async def save_auth(
        self,
        creds: Dict[str, Any],
        payload: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        if "cookies" in payload and isinstance(payload["cookies"], list):
            return {"cookies": payload["cookies"]}
        cookies = ctx.parse_cookies(payload.get("cookie_data", ""), default_domain=".cara.app")
        if not cookies:
            raise ValueError("CaraのCookieを解析できませんでした。")
        return {"cookies": cookies}

    async def healthcheck(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        if self.get_active_driver(creds) == "ext_browser":
            return {
                "logged_in": True,
                "account": "拡張ブラウザ方式",
                "message": "ChromeでCaraにログイン済みなら投稿できます",
            }

        cookies = creds.get("cookies") or []
        if not cookies:
            return {"logged_in": False, "account": None, "message": "Cookie未同期です。"}

        ok = await CaraAPIClient(cookies).check_login(ctx.http)
        if ok:
            return {"logged_in": True, "account": "Caraログイン済", "message": "Caraログイン成功"}
        return {"logged_in": False, "account": None, "message": "未ログイン、またはセッション切れです。"}

    async def post(
        self,
        creds: Dict[str, Any],
        media_bundle: Dict[str, Any],
        meta: Dict[str, Any],
        dry_run: bool,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        driver = self.get_active_driver(creds)
        opts = meta.get("site_options", {})

        target = media_bundle.get("gif")
        if not target:
            images = media_bundle.get("images") or []
            if images:
                target = images[0]
        if not target:
            raise ValueError("Cara投稿用のGIFまたは画像がありません。")

        target_path = Path(target)
        file_size_mb = target_path.stat().st_size / (1024 * 1024)
        if file_size_mb > 10.0:
            raise ValueError(f"CaraのGIF/画像上限(10MB)を超えています: {file_size_mb:.2f}MB")

        caption = (meta.get("caption") or "").strip()
        tags = meta.get("tags") or []
        if tags:
            tag_str = " ".join([f"#{t.lstrip('#')}" for t in tags if t.strip()])
            if tag_str and tag_str not in caption:
                caption = f"{caption}\n\n{tag_str}".strip()

        if driver == "ext_browser":
            if not ctx.ext or not ctx.ext.is_connected():
                raise RuntimeError("Chrome拡張機能が接続されていません。Chromeを起動し拡張機能を有効にしてください。")
            auto_submit = bool(opts.get("auto_submit", False))
            mode_label = "全自動投稿" if auto_submit else "半自動（入力後に手動確認）"
            if dry_run:
                return {
                    "success": True,
                    "dry_run": True,
                    "message": (
                        f"【Dry-run成功】Chrome拡張ブラウザ方式で準備OK "
                        f"({target_path.name}, {file_size_mb:.2f}MB, {mode_label})"
                    ),
                    "url": None,
                }

            job_id = meta.get("job_id")
            if not job_id:
                raise RuntimeError("job_id が指定されていません。")
            mime = mimetypes.guess_type(target_path.name)[0] or "image/gif"
            recipe = ctx.read_json("filler.json")
            media_url = ctx.local_media_url(job_id, target_path.name)
            ext_res = await ctx.ext.execute_task(
                "run_filler_recipe",
                {
                    "recipe": recipe,
                    "media_url": media_url,
                    "file_name": target_path.name,
                    "mime_type": mime,
                    "fields": {"caption": caption},
                    "auto_submit": auto_submit,
                },
                timeout=float(self.manifest.get("timeouts", {}).get("postMs", 120000)) / 1000.0,
            )
            return {
                "success": True,
                "dry_run": False,
                "url": None,
                "message": ext_res.get("message") or "Cara 投稿画面への入力を完了しました。",
                "ext_result": ext_res,
            }

        cookies = creds.get("cookies") or []
        if not cookies:
            raise RuntimeError("CaraのCookieが未設定です。")

        return await CaraAPIClient(cookies).post_artwork(
            client=ctx.http,
            image_path=target_path,
            caption=meta.get("caption", ""),
            tags=tags,
            dry_run=dry_run,
        )
