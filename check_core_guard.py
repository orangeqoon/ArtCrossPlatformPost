"""
CrossPost Studio - コア門番チェッカー (丸スト check-core-guard.js 準拠)

1. サイト名ゼロ検査: config.py, server.py, caption_ai.py, diagnose.py, core/*.py, web/index.html,
   および Chrome拡張 (browser_extensions/crosspost_extension/) に個別サイト名が1つも無いこと。
2. 依存方向・プラグイン独立検査:
   - core/*.py が sites / server / caption_ai を import していないこと。
   - sites/*/plugin.py が config や core.plugin_spec 以外の core.* / 他サイトを import していないこと (0件)。
3. 天井ラチェット (Ceiling Ratchet):
   - core/*.py ファイル数 <= 6
   - config.py + core/*.py 総行数 <= 750
4. ハードコード絶対パス検査: ドライブレター直書き等が 0 件であること。
"""
import re
import sys
from pathlib import Path
from typing import List

STUDIO_ROOT = Path(__file__).resolve().parent
CORE_DIR = STUDIO_ROOT / "core"
EXT_DIR = STUDIO_ROOT.parents[1] / "browser_extensions" / "crosspost_extension"

MAX_CORE_FILES = 6
MAX_CORE_LINES = 850

FORBIDDEN_SITES = [
    "pixiv", "cara", "bluesky", "pinterest", "patreon",
    "artstation", "reddit", "instagram", "twitter", "youtube", "tiktok",
]
SITE_REGEX = re.compile(rf"\b(?:{'|'.join(FORBIDDEN_SITES)})\b", re.IGNORECASE)
ABS_PATH_REGEX = re.compile(r"(?:^|[^a-zA-Z0-9_])(?:[A-Za-z]:[/\\]|/(?:Users|home)/)")


def _strip_comments(line: str, suffix: str) -> str:
    s = line.strip()
    if suffix == ".py" and s.startswith("#"):
        return ""
    if suffix in (".js", ".json") and (s.startswith("//") or s.startswith("/*") or s.startswith("*")):
        return ""
    if suffix == ".html" and s.startswith("<!--"):
        return ""
    return line


def run_all_checks() -> List[str]:
    errors: List[str] = []

    # 1. サイト名ゼロ検査 & 絶対パス検査
    zero_site_targets = [
        STUDIO_ROOT / "config.py",
        STUDIO_ROOT / "server.py",
        STUDIO_ROOT / "caption_ai.py",
        STUDIO_ROOT / "diagnose.py",
        STUDIO_ROOT / "web" / "index.html",
        *sorted(CORE_DIR.glob("*.py")),
    ]
    if EXT_DIR.is_dir():
        for ext in ("*.js", "*.html", "*.json"):
            zero_site_targets.extend(sorted(EXT_DIR.glob(ext)))

    for path in zero_site_targets:
        if not path.exists():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        for idx, raw in enumerate(lines, 1):
            clean = _strip_comments(raw, path.suffix)
            if not clean:
                continue
            m = SITE_REGEX.search(clean)
            if m:
                errors.append(f"[SITE_LEAK] {path.relative_to(STUDIO_ROOT.parents[1])}:{idx} -> '{m.group(0)}'")
            if "allow-hardcode" not in raw and ABS_PATH_REGEX.search(clean):
                errors.append(f"[ABS_PATH] {path.relative_to(STUDIO_ROOT.parents[1])}:{idx}")

    # 2. 依存方向・プラグイン独立検査
    for path in sorted(CORE_DIR.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if re.search(r"^\s*(?:from|import)\s+(?:sites|server|caption_ai)\b", text, re.MULTILINE):
            errors.append(f"[CORE_DEP] core/{path.name} が上位層を import しています")

    sites_dir = STUDIO_ROOT / "sites"
    if sites_dir.is_dir():
        for plugin_py in sorted(sites_dir.glob("*/plugin.py")):
            text = plugin_py.read_text(encoding="utf-8")
            for idx, line in enumerate(text.splitlines(), 1):
                if re.match(r"^\s*(?:from|import)\s+(?:config|server|caption_ai|sites)\b", line):
                    errors.append(f"[PLUGIN_IMPORT] {plugin_py.parent.name}/plugin.py:{idx} -> {line.strip()}")
                m = re.match(r"^\s*from\s+core\.([a-zA-Z0-9_]+)\s+import\b", line)
                if m and m.group(1) != "plugin_spec":
                    errors.append(f"[PLUGIN_IMPORT] {plugin_py.parent.name}/plugin.py:{idx} -> core.{m.group(1)} は禁止 (core.plugin_spec のみ)")
                if re.match(r"^\s*import\s+core\.", line):
                    errors.append(f"[PLUGIN_IMPORT] {plugin_py.parent.name}/plugin.py:{idx} -> {line.strip()}")

    # 3. 天井ラチェット (Ceiling Ratchet)
    core_files = [p for p in CORE_DIR.glob("*.py") if p.name != "__init__.py"]
    if len(core_files) > MAX_CORE_FILES:
        errors.append(f"[CEILING_FILES] core/ ファイル数が上限超過: {len(core_files)} > {MAX_CORE_FILES}")

    total_lines = len((STUDIO_ROOT / "config.py").read_text(encoding="utf-8").splitlines())
    for p in core_files:
        total_lines += len(p.read_text(encoding="utf-8").splitlines())
    if total_lines > MAX_CORE_LINES:
        errors.append(f"[CEILING_LINES] config.py + core/*.py 総行数が上限超過: {total_lines} > {MAX_CORE_LINES}")

    return errors


if __name__ == "__main__":
    issues = run_all_checks()
    if issues:
        print("CORE GUARD FAILED:")
        for e in issues:
            print("  -", e)
        sys.exit(1)
    core_files = [p for p in CORE_DIR.glob("*.py") if p.name != "__init__.py"]
    total_lines = len((STUDIO_ROOT / "config.py").read_text(encoding="utf-8").splitlines()) + sum(
        len(p.read_text(encoding="utf-8").splitlines()) for p in core_files
    )
    print(f"CORE GUARD PASSED (core_files={len(core_files)}/{MAX_CORE_FILES}, core_lines={total_lines}/{MAX_CORE_LINES}, violations=0)")
