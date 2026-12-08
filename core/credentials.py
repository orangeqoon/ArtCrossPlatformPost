import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from config import BASE_DIR, CREDENTIALS_FILE


def parse_cookie_input(text: str, default_domain: str, fallback_cookie_name: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    手貼りされた Cookie 入力（JSON配列 / 辞書 / Cookieヘッダ文字列 / 単体セッション値）を
    統一形式の Cookie リストへ変換する。
    """
    raw = (text or "").strip()
    if not raw:
        return []

    if raw.startswith("[") or raw.startswith("{"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                cookies = []
                for item in parsed:
                    if isinstance(item, dict) and "name" in item and "value" in item:
                        cookies.append({
                            "name": str(item["name"]).strip(),
                            "value": str(item["value"]).strip(),
                            "domain": item.get("domain", default_domain),
                            "path": item.get("path", "/"),
                            "httpOnly": item.get("httpOnly", True),
                            "secure": item.get("secure", True),
                        })
                if cookies:
                    return cookies
            elif isinstance(parsed, dict):
                return [
                    {
                        "name": str(k).strip(),
                        "value": str(v).strip(),
                        "domain": default_domain,
                        "path": "/",
                        "httpOnly": True,
                        "secure": True,
                    }
                    for k, v in parsed.items()
                ]
        except Exception:
            pass

    if "=" not in raw and fallback_cookie_name and len(raw) > 8:
        clean_val = raw.strip().strip("\"'")
        return [
            {
                "name": fallback_cookie_name,
                "value": clean_val,
                "domain": default_domain,
                "path": "/",
                "httpOnly": True,
                "secure": True,
            }
        ]

    cookies = []
    for item in re.split(r"[;\n]+", raw):
        item = item.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        k = k.strip()
        v = v.strip().strip("\"'")
        if k:
            cookies.append({
                "name": k,
                "value": v,
                "domain": default_domain,
                "path": "/",
                "httpOnly": True,
                "secure": True,
            })
    return cookies


class CredentialsStore:
    """
    暗号化なしのシンプルな平文JSON認証ストア。
    state/tokens/crosspost_credentials.json にサイト別の辞書として自己保持する。
    旧ファイル（cookies_store.json / bluesky_credentials.json）があれば読み取りのみで自動引き継ぎする。
    """

    def __init__(self, file_path: Path = CREDENTIALS_FILE, legacy_dir: Path = BASE_DIR):
        self.file_path = Path(file_path)
        self.legacy_dir = Path(legacy_dir)

    def _read_json(self, path: Path) -> Optional[Dict[str, Any]]:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def _migrate_legacy(self, data: Dict[str, Any]) -> bool:
        changed = False
        legacy_cookies = self._read_json(self.legacy_dir / "cookies_store.json")
        if legacy_cookies and isinstance(legacy_cookies.get("sites"), dict):
            for site_id, cookies in legacy_cookies["sites"].items():
                if cookies and not data.get(site_id, {}).get("cookies"):
                    data.setdefault(site_id, {})["cookies"] = cookies
                    changed = True

        legacy_bsky = None
        for cred_file in sorted(self.legacy_dir.glob("*_credentials.json")):
            site_id = cred_file.stem[: -len("_credentials")]
            if not site_id:
                continue
            cred_data = self._read_json(cred_file)
            if cred_data and not data.get(site_id):
                data[site_id] = cred_data
                changed = True
        return changed

    def load_all(self) -> Dict[str, Dict[str, Any]]:
        data = self._read_json(self.file_path) or {}
        if self._migrate_legacy(data):
            self.save_all(data)
        return data

    def save_all(self, data: Dict[str, Dict[str, Any]]) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.file_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_site(self, site_id: str) -> Dict[str, Any]:
        data = self.load_all()
        site_data = data.get(site_id)
        return dict(site_data) if isinstance(site_data, dict) else {}

    def set_site(self, site_id: str, site_data: Dict[str, Any]) -> Dict[str, Any]:
        data = self.load_all()
        data[site_id] = dict(site_data)
        self.save_all(data)
        return dict(data[site_id])

    def update_site(self, site_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        data = self.load_all()
        current = data.get(site_id)
        merged = dict(current) if isinstance(current, dict) else {}
        merged.update(patch)
        data[site_id] = merged
        self.save_all(data)
        return dict(merged)

    def clear_site(self, site_id: str) -> None:
        data = self.load_all()
        if site_id in data:
            del data[site_id]
            self.save_all(data)
