import asyncio
import base64
import logging
import mimetypes
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode
import httpx

from core.plugin_spec import PluginContext, SitePlugin

logger = logging.getLogger("crosspost")

API_BASE = "https://api.pinterest.com/v5"
OAUTH_AUTHORIZE_URL = "https://www.pinterest.com/oauth/"
OAUTH_TOKEN_URL = f"{API_BASE}/oauth/token"
OAUTH_SCOPES = "boards:read,boards:write,pins:read,pins:write,user_accounts:read"

MAX_TITLE = 100
MAX_DESCRIPTION = 500
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_VIDEO_BYTES = 2 * 1024 * 1024 * 1024


class PinterestPlugin(SitePlugin):
    """
    Pinterest 公式 API v5 プラグイン。
    - 動画アップロード時は MP4 をそのまま Video Pin（4ステップ非同期登録）として投稿
    - 静止画アップロード時は Image Pin（Base64）として 1 ステップ投稿
    """

    def get_active_driver(self, creds: Dict[str, Any]) -> str:
        if creds.get("driver"):
            return str(creds["driver"])
        if creds.get("access_token"):
            return "official_api"
        return str(self.manifest.get("defaultDriver") or "ext_browser")

    def login_needs(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        driver = self.get_active_driver(creds)
        if driver == "ext_browser":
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

        if creds.get("access_token"):
            return {
                "ready": True,
                "state": "ready",
                "need": None,
                "how": None,
                "message": "アクセストークン保持中",
            }
        if creds.get("app_id") and creds.get("app_secret"):
            return {
                "ready": False,
                "state": "incomplete",
                "need": "login",
                "how": "oauth",
                "message": "App ID / Secret は設定済みです。OAuth認可またはAccess Token貼り付けを行ってください。",
            }
        return {
            "ready": False,
            "state": "missing",
            "need": "access_token",
            "how": "token_or_oauth",
            "message": "Access Token（または App ID / App Secret）が未設定です。",
        }

    def get_oauth_url(self, creds: Dict[str, Any], redirect_uri: str) -> Optional[str]:
        app_id = (creds.get("app_id") or "").strip()
        if not app_id:
            return None
        query = urlencode({
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": OAUTH_SCOPES,
            "state": "crosspost_pinterest",
        })
        return f"{OAUTH_AUTHORIZE_URL}?{query}"

    @staticmethod
    def _basic_auth_header(app_id: str, app_secret: str) -> str:
        raw = f"{app_id}:{app_secret}".encode("utf-8")
        return "Basic " + base64.b64encode(raw).decode("ascii")

    async def handle_oauth_callback(
        self,
        creds: Dict[str, Any],
        code: str,
        redirect_uri: str,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        app_id = (creds.get("app_id") or "").strip()
        app_secret = (creds.get("app_secret") or "").strip()
        if not app_id or not app_secret:
            raise RuntimeError("App ID と App Secret を先に保存してください。")

        res = await ctx.http.post(
            OAUTH_TOKEN_URL,
            headers={
                "Authorization": self._basic_auth_header(app_id, app_secret),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        if res.status_code != 200:
            raise RuntimeError(f"Pinterest OAuth トークン交換失敗 (HTTP {res.status_code}): {res.text[:250]}")

        token_data = res.json()
        updated = dict(creds)
        updated["access_token"] = token_data["access_token"]
        if token_data.get("refresh_token"):
            updated["refresh_token"] = token_data["refresh_token"]
        return updated

    async def _refresh_access_token(
        self,
        creds: Dict[str, Any],
        http: httpx.AsyncClient,
    ) -> Optional[Dict[str, Any]]:
        app_id = (creds.get("app_id") or "").strip()
        app_secret = (creds.get("app_secret") or "").strip()
        refresh_token = (creds.get("refresh_token") or "").strip()
        if not (app_id and app_secret and refresh_token):
            return None

        res = await http.post(
            OAUTH_TOKEN_URL,
            headers={
                "Authorization": self._basic_auth_header(app_id, app_secret),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
        )
        if res.status_code != 200:
            return None
        token_data = res.json()
        updated = dict(creds)
        updated["access_token"] = token_data["access_token"]
        if token_data.get("refresh_token"):
            updated["refresh_token"] = token_data["refresh_token"]
        return updated

    async def save_auth(
        self,
        creds: Dict[str, Any],
        payload: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        updated = dict(creds)
        for key in ("access_token", "refresh_token", "app_id", "app_secret", "default_board_id"):
            if key in payload and str(payload[key]).strip():
                updated[key] = str(payload[key]).strip()

        if not updated.get("access_token") and not (updated.get("app_id") and updated.get("app_secret")):
            raise ValueError("Access Token または App ID / App Secret を入力してください。")
        return updated

    async def _request_with_refresh(
        self,
        method: str,
        url: str,
        creds: Dict[str, Any],
        http: httpx.AsyncClient,
        **kwargs: Any,
    ) -> tuple[httpx.Response, Optional[Dict[str, Any]]]:
        token = creds.get("access_token")
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {token}"
        res = await http.request(method, url, headers=headers, **kwargs)
        updated_creds = None
        if res.status_code == 401:
            refreshed = await self._refresh_access_token(creds, http)
            if refreshed and refreshed.get("access_token"):
                updated_creds = refreshed
                headers["Authorization"] = f"Bearer {refreshed['access_token']}"
                res = await http.request(method, url, headers=headers, **kwargs)
        return res, updated_creds

    async def healthcheck(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        if self.get_active_driver(creds) == "ext_browser":
            return {
                "logged_in": True,
                "account": "拡張ブラウザ方式",
                "message": "ChromeでPinterestにログイン済みなら投稿できます",
            }
        if not creds.get("access_token"):
            return {"logged_in": False, "account": None, "message": "Access Token が未設定です。"}

        try:
            res, updated = await self._request_with_refresh("GET", f"{API_BASE}/user_account", creds, ctx.http)
            if res.status_code == 200:
                data = res.json()
                username = data.get("username") or data.get("business_name") or "Pinterestユーザー"
                out: Dict[str, Any] = {
                    "logged_in": True,
                    "account": username,
                    "message": f"ログイン成功: {username}",
                }
                if updated:
                    out["updated_creds"] = updated
                return out
            return {
                "logged_in": False,
                "account": None,
                "message": f"認証エラー (HTTP {res.status_code})",
            }
        except Exception as e:
            return {"logged_in": False, "account": None, "message": f"接続エラー: {e}"}

    async def get_options(
        self,
        creds: Dict[str, Any],
        action: str,
        ctx: PluginContext,
    ) -> List[Dict[str, Any]]:
        if action != "list_boards" or not creds.get("access_token"):
            return []
        res, _ = await self._request_with_refresh(
            "GET",
            f"{API_BASE}/boards",
            creds,
            ctx.http,
            params={"page_size": 100},
        )
        if res.status_code != 200:
            raise RuntimeError(f"ボード一覧の取得に失敗しました (HTTP {res.status_code}): {res.text[:200]}")
        items = res.json().get("items") or []
        return [{"value": b["id"], "label": b.get("name") or b["id"]} for b in items if b.get("id")]

    async def _upload_video(
        self,
        video_path: Path,
        creds: Dict[str, Any],
        http: httpx.AsyncClient,
    ) -> tuple[str, Optional[Dict[str, Any]]]:
        reg_res, updated = await self._request_with_refresh(
            "POST",
            f"{API_BASE}/media",
            creds,
            http,
            json={"media_type": "video"},
        )
        active_creds = updated or creds
        if reg_res.status_code not in (200, 201):
            raise RuntimeError(f"Pinterest 動画アップロード登録失敗 (HTTP {reg_res.status_code}): {reg_res.text[:250]}")

        reg_data = reg_res.json()
        media_id = reg_data["media_id"]
        upload_url = reg_data["upload_url"]
        upload_params = reg_data.get("upload_parameters") or {}

        video_bytes = video_path.read_bytes()
        mime = mimetypes.guess_type(video_path.name)[0] or "video/mp4"
        if upload_params:
            up_res = await http.post(
                upload_url,
                data=upload_params,
                files={"file": (video_path.name, video_bytes, mime)},
            )
        else:
            up_res = await http.put(
                upload_url,
                content=video_bytes,
                headers={"Content-Type": mime},
            )
        if up_res.status_code not in (200, 201, 204):
            raise RuntimeError(f"Pinterest 動画ファイル送信失敗 (HTTP {up_res.status_code}): {up_res.text[:250]}")

        for _ in range(90):
            st_res, _ = await self._request_with_refresh(
                "GET",
                f"{API_BASE}/media/{media_id}",
                active_creds,
                http,
            )
            if st_res.status_code != 200:
                raise RuntimeError(f"Pinterest 動画処理確認エラー (HTTP {st_res.status_code})")
            status = st_res.json().get("status")
            if status == "succeeded":
                return media_id, updated
            if status == "failed":
                raise RuntimeError(f"Pinterest 側での動画エンコードに失敗しました: {st_res.text[:250]}")
            await asyncio.sleep(2.0)

        raise TimeoutError("Pinterest の動画処理待機がタイムアウトしました。")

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

        video_mp4: Optional[Path] = media_bundle.get("video_mp4")
        images: List[Path] = media_bundle.get("images") or []
        gif_path: Optional[Path] = media_bundle.get("gif")

        media_kind = None
        target_path: Optional[Path] = None
        if video_mp4 and video_mp4.exists():
            media_kind = "video"
            target_path = video_mp4
            if target_path.stat().st_size > MAX_VIDEO_BYTES:
                raise ValueError("Pinterestの動画上限(2GB)を超えています。")
        elif images:
            media_kind = "image"
            target_path = Path(images[0])
            if target_path.stat().st_size > MAX_IMAGE_BYTES:
                raise ValueError("Pinterestの画像上限(20MB)を超えています。")
        elif gif_path and gif_path.exists():
            media_kind = "image"
            target_path = gif_path
        else:
            raise ValueError("Pinterest 投稿用の動画または画像がありません。")

        title = (meta.get("title") or "")[:MAX_TITLE]
        tags = meta.get("tags") or []
        caption = (meta.get("caption") or "").strip()
        if tags:
            tag_line = " ".join(f"#{t.lstrip('#')}" for t in tags if t.strip())
            if tag_line and tag_line not in caption:
                caption = f"{caption}\n\n{tag_line}".strip()
        description = caption[:MAX_DESCRIPTION]
        link = (opts.get("link") or "").strip()

        if driver == "ext_browser":
            if not ctx.ext or not ctx.ext.is_connected():
                raise RuntimeError("Chrome拡張機能が接続されていません。Chromeを起動し拡張機能を有効にしてください。")
            auto_submit = bool(opts.get("auto_submit", False))
            mode_label = "全自動公開" if auto_submit else "半自動（入力後に手動確認）"
            size_mb = target_path.stat().st_size / (1024 * 1024)
            if dry_run:
                return {
                    "success": True,
                    "dry_run": True,
                    "message": (
                        f"【Dry-run成功】Chrome拡張ブラウザ方式で準備OK "
                        f"({target_path.name}, {size_mb:.2f}MB, {mode_label})"
                    ),
                    "url": None,
                }

            job_id = meta.get("job_id")
            if not job_id:
                raise RuntimeError("job_id が指定されていません。")
            mime = mimetypes.guess_type(target_path.name)[0] or (
                "video/mp4" if media_kind == "video" else "image/png"
            )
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
                        "description": description,
                        "link": link,
                        "board_name": (opts.get("board_name") or "").strip(),
                    },
                    "auto_submit": auto_submit,
                },
                timeout=float(self.manifest.get("timeouts", {}).get("postMs", 180000)) / 1000.0,
            )
            return {
                "success": True,
                "dry_run": False,
                "url": None,
                "message": ext_res.get("message") or "Pinterest 投稿画面への入力を完了しました。",
                "ext_result": ext_res,
            }

        if not creds.get("access_token"):
            raise RuntimeError("Pinterest の Access Token が未設定です。")

        board_id = (opts.get("board_id") or creds.get("default_board_id") or "").strip()
        if not board_id:
            raise ValueError("Pinterest の投稿先ボード（board_id）を選択してください。")

        if dry_run:
            health = await self.healthcheck(creds, ctx)
            if not health.get("logged_in"):
                raise RuntimeError(health.get("message") or "Pinterest 認証が無効です。")
            size_mb = target_path.stat().st_size / (1024 * 1024)
            out: Dict[str, Any] = {
                "success": True,
                "dry_run": True,
                "message": (
                    f"【Dry-run成功】{health.get('account')} 認証OK。"
                    f"ボードID={board_id}, 形式={media_kind} ({target_path.name}, {size_mb:.2f}MB)"
                ),
                "url": None,
            }
            if health.get("updated_creds"):
                out["updated_creds"] = health["updated_creds"]
            return out

        updated_creds = None
        if media_kind == "video":
            media_id, updated_creds = await self._upload_video(target_path, creds, ctx.http)
            media_source: Dict[str, Any] = {
                "source_type": "video_id",
                "media_id": media_id,
                "cover_image_key_frame_time": 0,
            }
        else:
            mime = mimetypes.guess_type(target_path.name)[0] or "image/png"
            b64 = base64.b64encode(target_path.read_bytes()).decode("ascii")
            media_source = {
                "source_type": "image_base64",
                "content_type": mime,
                "data": b64,
            }

        active_creds = updated_creds or creds
        pin_payload: Dict[str, Any] = {
            "board_id": board_id,
            "title": title,
            "description": description,
            "media_source": media_source,
        }
        if link:
            pin_payload["link"] = link

        res, refreshed_after = await self._request_with_refresh(
            "POST",
            f"{API_BASE}/pins",
            active_creds,
            ctx.http,
            json=pin_payload,
        )
        if res.status_code not in (200, 201):
            raise RuntimeError(f"Pinterest ピン作成失敗 (HTTP {res.status_code}): {res.text[:300]}")

        pin_data = res.json()
        pin_id = pin_data.get("id")
        pin_url = f"https://www.pinterest.com/pin/{pin_id}/" if pin_id else None
        result: Dict[str, Any] = {
            "success": True,
            "dry_run": False,
            "pin_id": pin_id,
            "url": pin_url,
            "message": f"Pinterest 投稿完了: {pin_url}",
        }
        final_updated = refreshed_after or updated_creds
        if final_updated:
            result["updated_creds"] = final_updated
        return result
