import asyncio
import json
import logging
import mimetypes
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
import httpx

from core.plugin_spec import PluginContext, SitePlugin

logger = logging.getLogger("crosspost")

MAX_IMAGES = 200
MAX_IMAGE_BYTES = 32 * 1024 * 1024
MAX_TITLE = 32
MAX_CAPTION = 3000
MAX_TAGS = 10
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".gif"}
VISIBILITY = {"public", "mypixiv", "private", "loginOnly", "unlisted"}


class PixivAPIClient:
    """Pixiv 内部 API クライアント"""

    BASE_URL = "https://www.pixiv.net"
    CREATE_URL = "https://www.pixiv.net/illustration/create"
    INIT_URL = "https://www.pixiv.net/ajax/work/create/illustration/init"
    POST_URL = "https://www.pixiv.net/ajax/work/create/illustration"
    PROGRESS_URL = "https://www.pixiv.net/ajax/work/create/illustration/progress"

    def __init__(self, cookies: List[Dict[str, Any]]):
        self.cookies = cookies
        self.cookie_str = "; ".join([f"{c['name']}={c['value']}" for c in cookies])
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            "Referer": self.CREATE_URL,
            "Origin": self.BASE_URL,
            "Cookie": self.cookie_str,
            "Accept": "application/json, text/plain, */*",
        }

    async def get_csrf_token(self, client: httpx.AsyncClient) -> str:
        res = await client.get(self.CREATE_URL, headers=self.headers, follow_redirects=True)
        if res.status_code != 200:
            raise RuntimeError(f"投稿ページの取得に失敗しました (HTTP {res.status_code})。Cookieが切れている可能性があります。")

        if "accounts.pixiv.net" in str(res.url) or "login" in str(res.url):
            raise RuntimeError("未ログイン状態です。Pixiv Cookieを再設定してください。")

        html = res.text

        m = re.search(r'<script\s+id="__NEXT_DATA__"\s+type="application/json">([^<]+)</script>', html)
        if m:
            try:
                data = json.loads(m.group(1))
                props = data.get("props", {}).get("pageProps", {})
                token = props.get("token") or props.get("common", {}).get("token")
                if token:
                    return token
            except Exception as e:
                logger.warning(f"[pixiv] Failed to parse __NEXT_DATA__: {e}")

        m = re.search(r'\\?"api\\?":\{\\?"token\\?":\\?"([a-f0-9]{32})', html)
        if m:
            return m.group(1)

        m = re.search(r'pixiv\.context\.token\s*=\s*["\']([a-f0-9]+)["\']', html)
        if m:
            return m.group(1)

        m = re.search(r'<meta\s+name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', html)
        if m:
            return m.group(1)

        raise RuntimeError("PixivのCSRFトークンを取得できませんでした。")

    async def init_check(self, client: httpx.AsyncClient, headers: Dict[str, str]) -> Dict[str, Any]:
        res = await client.get(self.INIT_URL, headers=headers)
        if res.status_code != 200:
            raise RuntimeError(f"Pixiv投稿の初期化に失敗しました (HTTP {res.status_code})")
        body = res.json().get("body") or {}
        if body.get("showCaptcha"):
            raise RuntimeError("PixivがreCAPTCHAを要求しています。ブラウザで一度手動投稿してから再度お試しください。")
        return body

    @staticmethod
    def validate_images(image_paths: List[Path]) -> None:
        if not image_paths:
            raise ValueError("画像が指定されていません。")
        if len(image_paths) > MAX_IMAGES:
            raise ValueError(f"Pixivの1回の投稿は最大{MAX_IMAGES}枚です ({len(image_paths)}枚)。")
        for p in image_paths:
            if not p.exists():
                raise FileNotFoundError(f"画像ファイルが存在しません: {p}")
            if p.suffix.lower() not in ALLOWED_EXT:
                raise ValueError(f"未対応の形式です (jpg/png/gifのみ): {p.name}")
            size = p.stat().st_size
            if size > MAX_IMAGE_BYTES:
                raise ValueError(f"1枚あたり32MBを超えています: {p.name} ({size / 1048576:.1f}MB)")

    @staticmethod
    def build_form(
        title: str,
        caption: str,
        tags: List[str],
        image_count: int,
        is_r18: bool,
        is_original: bool,
        is_ai: bool,
        visibility: str,
        allow_comment: bool = True,
        allow_tag_edit: bool = True,
    ) -> Dict[str, Any]:
        def b(v: bool) -> str:
            return "true" if v else "false"

        fields: Dict[str, Any] = {"title": title, "caption": caption}
        if tags:
            fields["tags[]"] = list(tags)
        fields.update({
            "allowTagEdit": b(allow_tag_edit),
            "xRestrict": "r18" if is_r18 else "general",
            "sexual": "false",
            "aiType": "aiGenerated" if is_ai else "notAiGenerated",
            "restrict": visibility,
            "allowComment": b(allow_comment),
            "original": b(is_original),
            "responseAutoAccept": "false",
            "gRecaptchaResponse": "",
        })
        for i in range(image_count):
            fields[f"imageOrder[{i}][type]"] = "newFile"
            fields[f"imageOrder[{i}][fileKey]"] = str(i)
        return fields

    async def wait_for_complete(
        self,
        client: httpx.AsyncClient,
        headers: Dict[str, str],
        convert_key: str,
        timeout: float = 300.0,
    ) -> Dict[str, Any]:
        waited = 0.0
        while waited < timeout:
            res = await client.get(self.PROGRESS_URL, headers=headers, params={"convertKey": convert_key})
            if res.status_code != 200:
                raise RuntimeError(f"Pixiv進捗確認エラー: HTTP {res.status_code}")
            body = res.json().get("body") or {}
            status = body.get("status")
            if status == "COMPLETE":
                return body
            if status == "FAILURE":
                raise RuntimeError(f"Pixiv側で投稿処理に失敗しました: {body}")
            await asyncio.sleep(1.0)
            waited += 1.0
        raise TimeoutError("Pixivの投稿処理がタイムアウトしました。")

    async def post_artwork(
        self,
        client: httpx.AsyncClient,
        image_paths: List[Path],
        title: str,
        caption: str,
        tags: List[str],
        is_r18: bool = False,
        is_original: bool = True,
        is_ai: bool = False,
        visibility: str = "public",
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        image_paths = [Path(p) for p in image_paths]
        self.validate_images(image_paths)
        if visibility not in VISIBILITY:
            raise ValueError(f"公開範囲が不正です: {visibility}")

        title_trimmed = (title or "無題")[:MAX_TITLE]
        caption_trimmed = (caption or "")[:MAX_CAPTION]
        tags_trimmed = [t.strip().lstrip("#") for t in (tags or []) if t and t.strip()][:MAX_TAGS]
        if not tags_trimmed:
            tags_trimmed = ["イラスト"]
        total_mb = sum(p.stat().st_size for p in image_paths) / 1048576

        token = await self.get_csrf_token(client)
        headers = dict(self.headers)
        headers["x-csrf-token"] = token

        init = await self.init_check(client, headers)
        if init.get("hasInProgressRequest"):
            logger.info("[pixiv] hasInProgressRequest=true")

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": (
                    f"【Dry-run成功】ログイン・トークン・投稿画面の検証OK。投稿はスキップしました "
                    f"({len(image_paths)}枚, 合計{total_mb:.2f}MB, タイトル: {title_trimmed}, "
                    f"公開範囲: {visibility}, タグ{len(tags_trimmed)}個)"
                ),
                "url": None,
            }

        form = self.build_form(
            title_trimmed, caption_trimmed, tags_trimmed, len(image_paths),
            is_r18, is_original, is_ai, visibility,
        )
        files = []
        for p in image_paths:
            mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            files.append(("files[]", (p.name, p.read_bytes(), mime)))

        res = await client.post(self.POST_URL, headers=headers, data=form, files=files)
        if res.status_code != 200:
            raise RuntimeError(f"Pixiv投稿APIエラー: HTTP {res.status_code} - {res.text[:300]}")
        data = res.json()
        if data.get("error"):
            raise RuntimeError(f"Pixiv投稿失敗: {data.get('message') or data}")
        convert_key = (data.get("body") or {}).get("convertKey")
        if not convert_key:
            raise RuntimeError(f"convertKeyが取得できませんでした: {str(data)[:300]}")

        done = await self.wait_for_complete(client, headers, convert_key)
        illust_id = done.get("illustId")
        url = f"https://www.pixiv.net/artworks/{illust_id}" if illust_id else None
        return {
            "success": True,
            "dry_run": False,
            "illust_id": illust_id,
            "url": url,
            "message": f"投稿完了: {url}",
        }


class PixivPlugin(SitePlugin):
    """Pixiv サイトプラグイン"""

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
                "message": "PixivのCookie（PHPSESSID）が未設定です。",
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
        cookie_text = payload.get("cookie_data", "")
        cookies = ctx.parse_cookies(
            cookie_text,
            default_domain=".pixiv.net",
            fallback_cookie_name="PHPSESSID",
        )
        if not cookies:
            raise ValueError("Cookieを解析できませんでした。PHPSESSIDまたはCookie文字列を確認してください。")
        return {"cookies": cookies}

    async def healthcheck(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        cookies = creds.get("cookies") or []
        if not cookies:
            return {"logged_in": False, "account": None, "message": "Cookie未同期です。"}

        cookie_str = "; ".join([f"{c['name']}={c['value']}" for c in cookies])
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
            "Referer": "https://www.pixiv.net/",
            "Cookie": cookie_str,
        }
        try:
            res = await ctx.http.get("https://www.pixiv.net/ajax/settings/self", headers=headers)
            if res.status_code == 200:
                body = res.json().get("body", {})
                status = body.get("user_status", {}) or {}
                user_id = status.get("user_id") or body.get("userId")
                user_name = status.get("user_account") or status.get("user_name") or body.get("name")
                if user_id and str(user_id) != "0":
                    return {
                        "logged_in": True,
                        "account": user_name,
                        "user_id": user_id,
                        "message": f"ログイン成功: {user_name}",
                    }
        except Exception as e:
            return {"logged_in": False, "account": None, "message": f"接続エラー: {e}"}

        return {"logged_in": False, "account": None, "message": "Pixivのセッションが切れているか、PHPSESSIDが無効です。"}

    async def post(
        self,
        creds: Dict[str, Any],
        media_bundle: Dict[str, Any],
        meta: Dict[str, Any],
        dry_run: bool,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        images = media_bundle.get("images") or []
        if not images and media_bundle.get("gif"):
            images = [media_bundle["gif"]]
        if not images:
            raise ValueError("Pixiv投稿用の画像（またはGIF）がありません。")

        opts = meta.get("site_options", {})
        if self.get_active_driver(creds) == "ext_browser":
            if not ctx.ext or not ctx.ext.is_connected():
                raise RuntimeError("Chrome拡張機能が接続されていません。Chromeを起動し拡張機能を有効にしてください。")
            target_path = Path(images[0])
            auto_submit = bool(opts.get("auto_submit", True))
            mode_label = "全自動投稿" if auto_submit else "半自動（入力後に手動確認）"
            size_mb = target_path.stat().st_size / (1024 * 1024)
            if dry_run:
                return {
                    "success": True,
                    "dry_run": True,
                    "message": f"【Dry-run成功】Chrome拡張ブラウザ方式で準備OK ({target_path.name}, {size_mb:.2f}MB, {mode_label})",
                    "url": None,
                }
            job_id = meta.get("job_id")
            if not job_id:
                raise RuntimeError("job_id が指定されていません。")
            mime = mimetypes.guess_type(target_path.name)[0] or "image/png"
            recipe = ctx.read_json("filler.json")
            media_url = ctx.local_media_url(job_id, target_path.name)
            tags_list = [t.strip().lstrip("#") for t in (meta.get("tags") or []) if t and t.strip()]
            if not tags_list:
                tags_list = ["イラスト"]
            ext_res = await ctx.ext.execute_task(
                "run_filler_recipe",
                {
                    "recipe": recipe,
                    "media_url": media_url,
                    "file_name": target_path.name,
                    "mime_type": mime,
                    "fields": {
                        "title": (meta.get("title") or "無題")[:MAX_TITLE],
                        "caption": (meta.get("caption") or "")[:MAX_CAPTION],
                        "tags_text": " ".join(tags_list[:MAX_TAGS]),
                    },
                    "auto_submit": auto_submit,
                },
                timeout=float(self.manifest.get("timeouts", {}).get("postMs", 180000)) / 1000.0,
            )
            return {
                "success": True,
                "dry_run": False,
                "url": None,
                "message": ext_res.get("message") or "Pixiv 投稿画面への入力を完了しました。",
                "ext_result": ext_res,
            }

        cookies = creds.get("cookies") or []
        if not cookies:
            raise RuntimeError("PixivのCookieが未設定です。")

        client = PixivAPIClient(cookies)
        return await client.post_artwork(
            client=ctx.http,
            image_paths=images,
            title=meta.get("title", ""),
            caption=meta.get("caption", ""),
            tags=meta.get("tags", []),
            is_r18=bool(meta.get("is_r18", False)),
            is_original=bool(meta.get("is_original", True)),
            is_ai=bool(opts.get("is_ai", False)),
            visibility=opts.get("visibility", "public"),
            dry_run=dry_run,
        )
