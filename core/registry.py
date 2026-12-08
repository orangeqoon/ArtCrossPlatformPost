import importlib.util
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import CORE_API_VERSION
from core.plugin_spec import SitePlugin

logger = logging.getLogger("crosspost")


class PluginRegistry:
    """sites/<site_id>/ 配下のプラグインを動的に検出・ロード・リロードする登録簿。"""

    def __init__(self, sites_dir: Path):
        self.sites_dir = Path(sites_dir)
        self._plugins: Dict[str, SitePlugin] = {}
        self.skipped: Dict[str, str] = {}
        self.discover()

    def _load_one(self, entry: Path) -> Optional[SitePlugin]:
        manifest_path = entry / "manifest.json"
        plugin_path = entry / "plugin.py"
        if not manifest_path.exists() or not plugin_path.exists():
            return None

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        site_id = manifest["id"]
        req_api = int(manifest.get("coreApi", 1))
        if req_api > CORE_API_VERSION:
            self.skipped[site_id] = f"core-api-too-new (requires {req_api}, core={CORE_API_VERSION})"
            logger.warning(f"[registry] Skipped {site_id}: {self.skipped[site_id]}")
            return None

        module_name = f"crosspost_site_{site_id}"
        if module_name in sys.modules:
            del sys.modules[module_name]

        spec = importlib.util.spec_from_file_location(module_name, str(plugin_path))
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Failed to load spec for {plugin_path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)

        plugin_cls = None
        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if isinstance(attr, type) and issubclass(attr, SitePlugin) and attr is not SitePlugin:
                plugin_cls = attr
                break

        if plugin_cls is None:
            raise RuntimeError(f"No SitePlugin subclass found in {plugin_path}")

        self.skipped.pop(site_id, None)
        return plugin_cls(manifest=manifest, plugin_dir=entry)

    def discover(self) -> None:
        self._plugins.clear()
        self.skipped.clear()
        if not self.sites_dir.is_dir():
            return

        for entry in sorted(self.sites_dir.iterdir()):
            if not entry.is_dir() or entry.name.startswith("_") or entry.name.startswith("."):
                continue
            try:
                plugin = self._load_one(entry)
                if plugin is not None:
                    self._plugins[plugin.site_id] = plugin
                    logger.info(f"[registry] Loaded site plugin: {plugin.site_id} ({plugin.name})")
            except Exception as e:
                self.skipped[entry.name] = str(e)
                logger.error(f"[registry] Failed to load plugin in {entry}: {e}")

    def reload_plugin(self, site_id: str) -> Dict[str, Any]:
        entry = self.sites_dir / site_id
        if not entry.is_dir():
            raise FileNotFoundError(f"Plugin directory not found: {site_id}")
        plugin = self._load_one(entry)
        if plugin is None:
            reason = self.skipped.get(site_id, "invalid-manifest-or-skipped")
            raise RuntimeError(reason)
        self._plugins[plugin.site_id] = plugin
        return {"reloaded": plugin.site_id, "version": plugin.manifest.get("version")}

    def get(self, site_id: str) -> Optional[SitePlugin]:
        return self._plugins.get(site_id)

    def all(self) -> Dict[str, SitePlugin]:
        return dict(self._plugins)

    def list_manifests(self) -> List[Dict[str, Any]]:
        items = [p.manifest for p in self._plugins.values()]
        items.sort(key=lambda m: (m.get("order", 100), m.get("id", "")))
        return items

    def list_cookie_targets(self) -> List[Dict[str, Any]]:
        targets: List[Dict[str, Any]] = []
        for manifest in self.list_manifests():
            cookie_target = manifest.get("auth", {}).get("cookieTarget")
            if isinstance(cookie_target, dict) and (cookie_target.get("urls") or cookie_target.get("domains")):
                targets.append({
                    "site": manifest["id"],
                    "urls": list(cookie_target.get("urls") or []),
                    "domains": list(cookie_target.get("domains") or []),
                })
        return targets
