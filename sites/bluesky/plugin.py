import io
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
from PIL import Image

from core.plugin_spec import PluginContext, SitePlugin

logger = logging.getLogger("crosspost")

DEFAULT_PDS = "https://bsky.social"
MAX_IMAGES = 4
MAX_TEXT_GRAPHEMES = 300
MAX_IMAGE_BYTES = 950_000
ALLOWED_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp"}

_TAG_RE = re.compile(r"(?<![\w#])#([^\s#]+)")
_URL_RE = re.compile(r"https?://[^\s]+")


def _graphemes(text: str) -> int:
    return len(text)


def compose_text(caption: str, tags: List[str]) -> str:
    caption = (caption or "").strip()
    existing = {m.group(1).lower() for m in _TAG_RE.finditer(caption)}
    extra = []
    for t in tags or []:
        t = t.strip().lstrip("#")
        if t and t.lower() not in existing:
            extra.append(f"#{t}")
            existing.add(t.lower())

    tag_line = " ".join(extra)
    if tag_line and _graphemes(caption) + 2 + _graphemes(tag_line) > MAX_TEXT_GRAPHEMES:
        while extra and _graphemes(caption) + 2 + _graphemes(" ".join(extra)) > MAX_TEXT_GRAPHEMES:
            extra.pop()
        tag_line = " ".join(extra)

    text = caption if not tag_line else (f"{caption}\n\n{tag_line}" if caption else tag_line)
    if _graphemes(text) > MAX_TEXT_GRAPHEMES:
        text = text[: MAX_TEXT_GRAPHEMES - 1] + "…"
    return text


def build_facets(text: str) -> List[Dict[str, Any]]:
    facets: List[Dict[str, Any]] = []

    def byte_range(m: "re.Match") -> Tuple[int, int]:
        start = len(text[: m.start()].encode("utf-8"))
        return start, start + len(m.group(0).encode("utf-8"))

    for m in _URL_RE.finditer(text):
        s, e = byte_range(m)
        facets.append({
            "index": {"byteStart": s, "byteEnd": e},
            "features": [{"$type": "app.bsky.richtext.facet#link", "uri": m.group(0)}],
        })
    for m in _TAG_RE.finditer(text):
        s, e = byte_range(m)
        facets.append({
            "index": {"byteStart": s, "byteEnd": e},
            "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": m.group(1)}],
        })
    return facets


def prepare_image(path: Path) -> Tuple[bytes, str, Tuple[int, int]]:
    raw = path.read_bytes()
    with Image.open(io.BytesIO(raw)) as im:
        size = im.size
        fmt = (im.format or "").upper()
        animated = getattr(im, "is_animated", False)
        if len(raw) <= MAX_IMAGE_BYTES and fmt in ("JPEG", "PNG") and not animated:
            return raw, "image/jpeg" if fmt == "JPEG" else "image/png", size

        im.seek(0)
        img = im.convert("RGBA") if im.mode in ("P", "LA", "RGBA") else im.convert("RGB")
        if img.mode == "RGBA":
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg

    max_dim = 2000
    quality = 90
    while True:
        work = img
        if max(work.size) > max_dim:
            ratio = max_dim / max(work.size)
            work = work.resize((max(1, int(work.width * ratio)), max(1, int(work.height * ratio))), Image.LANCZOS)
        buf = io.BytesIO()
        work.save(buf, format="JPEG", quality=quality, optimize=True)
        data = buf.getvalue()
        if len(data) <= MAX_IMAGE_BYTES:
            return data, "image/jpeg", work.size
        if quality > 60:
            quality -= 10
        elif max_dim > 600:
            max_dim = int(max_dim * 0.8)
        else:
            raise ValueError(f"画像を1MB以下に圧縮できませんでした: {path.name}")


class BlueskyClient:
    """Bluesky (AT Protocol) 公式APIクライアント"""

    def __init__(self, handle: str, app_password: str, pds: str = DEFAULT_PDS):
        self.handle = handle.strip().lstrip("@")
        self.app_password = app_password.strip()
        self.pds = pds.rstrip("/")
        self.did: Optional[str] = None
        self.access_jwt: Optional[str] = None

    async def login(self, client: httpx.AsyncClient) -> Dict[str, Any]:
        res = await client.post(
            f"{self.pds}/xrpc/com.atproto.server.createSession",
            json={"identifier": self.handle, "password": self.app_password},
        )
        if res.status_code != 200:
            try:
                msg = res.json().get("message") or res.text
            except Exception:
                msg = res.text
            raise RuntimeError(f"Blueskyにログインできませんでした: {msg[:200]}")
        data = res.json()
        self.did = data["did"]
        self.access_jwt = data["accessJwt"]
        self.handle = data.get("handle", self.handle)
        for svc in (data.get("didDoc") or {}).get("service", []) or []:
            if svc.get("type") == "AtprotoPersonalDataServer" and svc.get("serviceEndpoint"):
                self.pds = svc["serviceEndpoint"].rstrip("/")
                break
        return data

    def _auth(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self.access_jwt}"}

    @staticmethod
    def validate_images(image_paths: List[Path]) -> None:
        if not image_paths:
            raise ValueError("画像が指定されていません。")
        if len(image_paths) > MAX_IMAGES:
            raise ValueError(f"Blueskyは1投稿につき画像{MAX_IMAGES}枚までです ({len(image_paths)}枚)。")
        for p in image_paths:
            if not p.exists():
                raise FileNotFoundError(f"画像ファイルが存在しません: {p}")
            if p.suffix.lower() not in ALLOWED_EXT:
                raise ValueError(f"未対応の形式です: {p.name}")

    async def post_artwork(
        self,
        client: httpx.AsyncClient,
        image_paths: List[Path],
        caption: str,
        tags: List[str],
        alt_text: str = "",
        is_r18: bool = False,
        langs: Optional[List[str]] = None,
        dry_run: bool = True,
    ) -> Dict[str, Any]:
        image_paths = [Path(p) for p in image_paths]
        self.validate_images(image_paths)

        text = compose_text(caption, tags)
        if not text.strip():
            raise ValueError("本文が空です。")

        prepared = [prepare_image(p) for p in image_paths]
        total_kb = sum(len(b) for b, _, _ in prepared) / 1024

        await self.login(client)

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": (
                    f"【Dry-run成功】@{self.handle} でログインOK。投稿はスキップしました "
                    f"(画像{len(prepared)}枚, 圧縮後{total_kb:.0f}KB, 本文{len(text)}文字)"
                ),
                "preview_text": text,
                "url": None,
            }

        images = []
        for (data, mime, (w, h)), p in zip(prepared, image_paths):
            res = await client.post(
                f"{self.pds}/xrpc/com.atproto.repo.uploadBlob",
                headers={**self._auth(), "Content-Type": mime},
                content=data,
            )
            if res.status_code != 200:
                raise RuntimeError(f"画像アップロード失敗 ({p.name}): HTTP {res.status_code} {res.text[:200]}")
            images.append({
                "alt": (alt_text or "")[:1000],
                "image": res.json()["blob"],
                "aspectRatio": {"width": w, "height": h},
            })

        record: Dict[str, Any] = {
            "$type": "app.bsky.feed.post",
            "text": text,
            "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "langs": langs or ["ja"],
            "embed": {"$type": "app.bsky.embed.images", "images": images},
        }
        facets = build_facets(text)
        if facets:
            record["facets"] = facets
        if is_r18:
            record["labels"] = {
                "$type": "com.atproto.label.defs#selfLabels",
                "values": [{"val": "porn"}],
            }

        res = await client.post(
            f"{self.pds}/xrpc/com.atproto.repo.createRecord",
            headers=self._auth(),
            json={"repo": self.did, "collection": "app.bsky.feed.post", "record": record},
        )
        if res.status_code != 200:
            raise RuntimeError(f"Bluesky投稿失敗: HTTP {res.status_code} {res.text[:300]}")
        uri = res.json()["uri"]
        rkey = uri.rsplit("/", 1)[-1]
        url = f"https://bsky.app/profile/{self.handle}/post/{rkey}"
        return {"success": True, "dry_run": False, "uri": uri, "url": url, "message": f"投稿完了: {url}"}


class BlueskyPlugin(SitePlugin):
    """Bluesky サイトプラグイン"""

    def login_needs(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        if not creds.get("handle") or not creds.get("app_password"):
            return {
                "ready": False,
                "state": "missing",
                "need": "app_password",
                "how": "credentials",
                "message": "ハンドルとアプリパスワードが未設定です。",
            }
        return {
            "ready": True,
            "state": "ready",
            "need": None,
            "how": None,
            "message": f"設定済み (@{creds['handle']})",
        }

    async def save_auth(
        self,
        creds: Dict[str, Any],
        payload: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        handle = (payload.get("handle") or "").strip().lstrip("@")
        app_password = (payload.get("app_password") or "").strip()
        if not handle or not app_password:
            raise ValueError("ハンドルとアプリパスワードを入力してください。")
        client = BlueskyClient(handle, app_password)
        await client.login(ctx.http)
        return {"handle": client.handle, "app_password": app_password}

    async def healthcheck(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        handle = creds.get("handle")
        app_password = creds.get("app_password")
        if not handle or not app_password:
            return {"logged_in": False, "account": None, "message": "未設定です。"}
        try:
            client = BlueskyClient(handle, app_password)
            await client.login(ctx.http)
            return {
                "logged_in": True,
                "account": f"@{client.handle}",
                "message": f"ログイン成功: @{client.handle}",
            }
        except Exception as e:
            return {"logged_in": False, "account": None, "message": str(e)}

    async def post(
        self,
        creds: Dict[str, Any],
        media_bundle: Dict[str, Any],
        meta: Dict[str, Any],
        dry_run: bool,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        handle = creds.get("handle")
        app_password = creds.get("app_password")
        if not handle or not app_password:
            raise RuntimeError("Blueskyの認証情報が未設定です。")

        images = media_bundle.get("images") or []
        if not images and media_bundle.get("gif"):
            images = [media_bundle["gif"]]
        if not images:
            raise ValueError("Bluesky投稿用の画像がありません。")

        return await BlueskyClient(handle, app_password).post_artwork(
            client=ctx.http,
            image_paths=images[:MAX_IMAGES],
            caption=meta.get("caption", ""),
            tags=meta.get("tags", []),
            alt_text=meta.get("title", ""),
            is_r18=bool(meta.get("is_r18", False)),
            dry_run=dry_run,
        )
