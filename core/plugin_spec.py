from abc import ABC, abstractmethod
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import httpx

from config import CORE_API_VERSION, HOST, PORT
from core.converter import compress_image_bytes
from core.credentials import parse_cookie_input


@dataclass
class PluginContext:
    """
    プラグインへ渡される唯一の契約口（丸スト式 ctx）。
    プラグインは config や core.* を直接 import せず、すべてこの ctx 経由で機能を使う。
    """

    site_id: str
    plugin_dir: Path
    manifest: Dict[str, Any]
    http: Optional[httpx.AsyncClient] = None
    ext: Optional[Any] = None
    ext_connected: bool = False
    core_api: int = CORE_API_VERSION

    def parse_cookies(
        self,
        text: str,
        default_domain: str,
        fallback_cookie_name: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        return parse_cookie_input(
            text=text,
            default_domain=default_domain,
            fallback_cookie_name=fallback_cookie_name,
        )

    def compress_image(
        self,
        path: Path,
        max_bytes: int = 950_000,
        max_dim: int = 2000,
    ) -> Tuple[bytes, str, Tuple[int, int]]:
        return compress_image_bytes(path=path, max_bytes=max_bytes, max_dim=max_dim)

    def local_media_url(self, job_id: str, filename: str) -> str:
        safe_name = Path(filename).name
        return f"http://{HOST}:{PORT}/api/jobs/{job_id}/media/{safe_name}"

    def read_json(self, rel_path: str) -> Dict[str, Any]:
        target = (self.plugin_dir / rel_path).resolve()
        if self.plugin_dir.resolve() not in target.parents:
            raise ValueError("プラグインフォルダ外へのアクセスは禁止されています")
        return json.loads(target.read_text(encoding="utf-8"))


class SitePlugin(ABC):
    """
    すべてのサイト投稿プラグインの基底契約クラス。
    各プラグインは sites/<site_id>/manifest.json と sites/<site_id>/plugin.py に自己完結する。
    """

    def __init__(self, manifest: Dict[str, Any], plugin_dir: Path):
        self.manifest = manifest
        self.plugin_dir = plugin_dir
        self.site_id: str = manifest["id"]
        self.name: str = manifest["name"]

    def build_ctx(
        self,
        http: Optional[httpx.AsyncClient] = None,
        ext: Optional[Any] = None,
        ext_connected: Optional[bool] = None,
    ) -> PluginContext:
        connected = bool(ext_connected) if ext_connected is not None else bool(ext and ext.is_connected())
        return PluginContext(
            site_id=self.site_id,
            plugin_dir=self.plugin_dir,
            manifest=self.manifest,
            http=http,
            ext=ext,
            ext_connected=connected,
        )

    def get_active_driver(self, creds: Dict[str, Any]) -> str:
        """現在の設定から有効な投稿ドライバーIDを返す。"""
        return str(creds.get("driver") or self.manifest.get("defaultDriver") or "default")

    @abstractmethod
    def login_needs(self, creds: Dict[str, Any], ctx: PluginContext) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def save_auth(
        self,
        creds: Dict[str, Any],
        payload: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def healthcheck(
        self,
        creds: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    async def get_options(
        self,
        creds: Dict[str, Any],
        action: str,
        ctx: PluginContext,
    ) -> List[Dict[str, Any]]:
        return []

    def get_oauth_url(self, creds: Dict[str, Any], redirect_uri: str) -> Optional[str]:
        return None

    async def handle_oauth_callback(
        self,
        creds: Dict[str, Any],
        code: str,
        redirect_uri: str,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        raise NotImplementedError("OAuth callback is not supported by this plugin")

    async def call_action(
        self,
        action: str,
        payload: Dict[str, Any],
        creds: Dict[str, Any],
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        """プラグイン固有の汎用RPCアクション口。"""
        raise ValueError(f"Unsupported action: {action}")

    @abstractmethod
    async def post(
        self,
        creds: Dict[str, Any],
        media_bundle: Dict[str, Any],
        meta: Dict[str, Any],
        dry_run: bool,
        ctx: PluginContext,
    ) -> Dict[str, Any]:
        raise NotImplementedError
