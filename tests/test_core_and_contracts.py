import asyncio
import importlib.util
import json
import shutil
import tempfile
from pathlib import Path
import httpx
from httpx import ASGITransport, AsyncClient
from PIL import Image

from caption_ai import generate_site_captions
import check_core_guard
from core.credentials import CredentialsStore, parse_cookie_input
from core.ext_bridge import ExtensionBridge
from core.registry import PluginRegistry
from core.runner import run_fanout_post
import server as server_mod

STUDIO_ROOT = Path(__file__).resolve().parents[1]


def test_core_guard_passes():
    issues = check_core_guard.run_all_checks()
    assert not issues, f"Core Guard violations: {issues}"


def test_zero_plugin_boot_and_caption(tmp_path: Path):
    """核だけで動く試験: プラグイン0個でもレジストリ・AI生成・FastAPI窓口がエラーなく動くこと"""
    empty_sites = tmp_path / "empty_sites"
    empty_sites.mkdir()

    reg = PluginRegistry(empty_sites)
    assert reg.all() == {}
    assert reg.list_manifests() == []
    assert reg.list_cookie_targets() == []
    assert generate_site_captions({"title": "Empty"}, manifests=[]) == {}

    orig_reg = server_mod.registry
    try:
        server_mod.registry = reg

        async def run():
            async with AsyncClient(transport=ASGITransport(app=server_mod.app), base_url="http://test") as ac:
                r1 = await ac.get("/api/plugins")
                assert r1.status_code == 200 and r1.json()["plugins"] == []
                r2 = await ac.get("/api/ext/targets")
                assert r2.status_code == 200 and r2.json()["targets"] == []
                r3 = await ac.get("/api/auth/status")
                assert r3.status_code == 200 and r3.json()["sites"] == {}

        asyncio.run(run())
    finally:
        server_mod.registry = orig_reg


def test_one_out_resilience(tmp_path: Path):
    """1つ抜き試験 (PLAN-X P5): 全プラグインを1つずつ抜いても残りが正常にロード＆動作すること"""
    src_sites = STUDIO_ROOT / "sites"
    all_dirs = [d for d in sorted(src_sites.iterdir()) if d.is_dir() and (d / "manifest.json").exists()]
    assert len(all_dirs) >= 4

    for excluded in all_dirs:
        sub_sites = tmp_path / f"without_{excluded.name}"
        sub_sites.mkdir()
        for d in all_dirs:
            if d.name != excluded.name:
                shutil.copytree(d, sub_sites / d.name)

        reg = PluginRegistry(sub_sites)
        assert excluded.name not in reg.all()
        assert len(reg.all()) == len(all_dirs) - 1
        captions = generate_site_captions({"title": "OneOut"}, manifests=reg.list_manifests())
        assert set(captions.keys()) == set(reg.all().keys())


def test_core_api_version_and_hot_reload(tmp_path: Path):
    """coreApi バージョン超過プラグインはスキップされ、正常プラグインはホットリロードできること"""
    sites_dir = tmp_path / "sites"
    bad_dir = sites_dir / "future_site"
    bad_dir.mkdir(parents=True)
    (bad_dir / "manifest.json").write_text(json.dumps({"id": "future_site", "name": "Future", "coreApi": 999}), encoding="utf-8")
    (bad_dir / "plugin.py").write_text("from core.plugin_spec import SitePlugin\n", encoding="utf-8")

    reg = PluginRegistry(sites_dir)
    assert "future_site" not in reg.all()
    assert "future_site" in reg.skipped

    real_reg = PluginRegistry(STUDIO_ROOT / "sites")
    first_id = next(iter(real_reg.all().keys()))
    info = real_reg.reload_plugin(first_id)
    assert info["reloaded"] == first_id


def test_plain_credentials_and_fanout_isolation(tmp_path: Path):
    store_file = tmp_path / "state" / "tokens" / "crosspost_credentials.json"
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    (legacy_dir / "sample_credentials.json").write_text(json.dumps({"token": "abc"}), encoding="utf-8")

    store = CredentialsStore(file_path=store_file, legacy_dir=legacy_dir)
    assert store.get_site("sample")["token"] == "abc"
    assert parse_cookie_input("val_123456789", ".example.com", fallback_cookie_name="SID")[0]["name"] == "SID"

    # Fanout 障害隔離テスト
    img = tmp_path / "pic.png"
    Image.new("RGB", (32, 32), (100, 120, 140)).save(img)
    reg = PluginRegistry(STUDIO_ROOT / "sites")
    plugins = list(reg.all().values())[:2]
    results = asyncio.run(
        run_fanout_post(
            plugins,
            CredentialsStore(file_path=tmp_path / "empty_creds.json", legacy_dir=tmp_path),
            {"images": [img], "video_mp4": None, "gif": None},
            {"title": "T", "caption": "C", "tags": []},
            dry_run=True,
        )
    )
    assert len(results) == len(plugins)


def test_ext_bridge_disconnect_error():
    bridge = ExtensionBridge()
    try:
        asyncio.run(bridge.execute_task("run_filler_recipe", {}))
        assert False, "RuntimeError expected"
    except RuntimeError:
        pass


def run_bundled_site_tests(base_tmp: Path) -> int:
    """sites/*/test_plugin.py を自動検出して実行 (PLAN-X P4)"""
    count = 0
    for test_file in sorted((STUDIO_ROOT / "sites").glob("*/test_plugin.py")):
        spec = importlib.util.spec_from_file_location(f"site_test_{test_file.parent.name}", str(test_file))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for attr in dir(mod):
            if attr.startswith("test_"):
                fn = getattr(mod, attr)
                sub = base_tmp / f"site_{test_file.parent.name}_{attr}"
                sub.mkdir(parents=True, exist_ok=True)
                fn(sub)
                count += 1
    return count


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        for sub in ("zero", "oneout", "api", "creds"):
            (p / sub).mkdir()
        test_core_guard_passes()
        test_zero_plugin_boot_and_caption(p / "zero")
        test_one_out_resilience(p / "oneout")
        test_core_api_version_and_hot_reload(p / "api")
        test_plain_credentials_and_fanout_isolation(p / "creds")
        test_ext_bridge_disconnect_error()
        site_cnt = run_bundled_site_tests(p)
        print(f"ALL CORE, CONTRACT & {site_cnt} BUNDLED SITE TESTS PASSED")
