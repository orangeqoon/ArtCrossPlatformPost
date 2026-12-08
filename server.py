import asyncio
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import httpx
from fastapi import FastAPI, File, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from caption_ai import generate_site_captions
from config import BASE_DIR, HOST, JOBS_DIR, PORT
from core.converter import convert_to_loop_gif, get_media_info
from core.credentials import CredentialsStore
from core.ext_bridge import ExtensionBridge
from core.registry import PluginRegistry
from core.runner import ensure_media_for_plugins, run_fanout_post

app = FastAPI(title="CrossPost Studio")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

creds_store = CredentialsStore()
registry = PluginRegistry(BASE_DIR / "sites")
ext_bridge = ExtensionBridge()

STATIC_DIR = BASE_DIR / "web" / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

jobs_db: Dict[str, Dict[str, Any]] = {}


@app.get("/", response_class=HTMLResponse)
async def index():
    html_file = BASE_DIR / "web" / "index.html"
    if html_file.exists():
        return html_file.read_text(encoding="utf-8")
    return "<h1>CrossPost Studio</h1>"


@app.get("/api/plugins")
async def list_plugins():
    """登録済みプラグイン一覧とそれぞれの login_needs / activeDriver を返す"""
    ext_ok = ext_bridge.is_connected()
    items = []
    for manifest in registry.list_manifests():
        site_id = manifest["id"]
        plugin = registry.get(site_id)
        creds = creds_store.get_site(site_id)
        ctx = plugin.build_ctx(ext=ext_bridge, ext_connected=ext_ok) if plugin else None
        needs = plugin.login_needs(creds, ctx) if (plugin and ctx) else {"ready": False, "state": "missing"}
        active_driver = plugin.get_active_driver(creds) if plugin else "default"
        items.append({**manifest, "loginNeeds": needs, "activeDriver": active_driver})
    return JSONResponse({
        "success": True,
        "extConnected": ext_ok,
        "plugins": items,
        "skipped": registry.skipped,
    })


@app.post("/api/plugins/{site_id}/reload")
async def reload_single_plugin(site_id: str):
    """単一プラグインのホットリロード（無停止再読込）"""
    try:
        info = registry.reload_plugin(site_id)
        await ext_bridge.broadcast_targets(registry.list_cookie_targets())
        return JSONResponse({"success": True, **info})
    except FileNotFoundError as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=404)
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)


@app.post("/api/plugins/{site_id}/call/{action}")
async def call_plugin_action(site_id: str, action: str, request: Request):
    """プラグイン固有の汎用RPCアクション中継口"""
    plugin = registry.get(site_id)
    if not plugin:
        return JSONResponse({"success": False, "error": f"未登録のプラグイン: {site_id}"}, status_code=404)
    try:
        payload = await request.json()
    except Exception:
        payload = {}

    creds = creds_store.get_site(site_id)
    try:
        async with httpx.AsyncClient(timeout=20.0) as http:
            ctx = plugin.build_ctx(http=http, ext=ext_bridge)
            data = await plugin.call_action(action, payload, creds, ctx)
            if isinstance(data, dict) and isinstance(data.get("updated_creds"), dict):
                creds_store.set_site(site_id, data.pop("updated_creds"))
        return JSONResponse({"success": True, "data": data})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)


@app.websocket("/api/ext/ws")
async def ext_websocket(ws: WebSocket):
    """Chrome拡張機能との双方向接続エンドポイント"""
    await ext_bridge.connect(ws)
    try:
        await ws.send_json({"type": "config_targets", "targets": registry.list_cookie_targets()})
        while True:
            raw = await ws.receive_text()
            await ext_bridge.handle_message(raw)
    except WebSocketDisconnect:
        ext_bridge.disconnect(ws)
    except Exception:
        ext_bridge.disconnect(ws)


@app.get("/api/ext/status")
async def get_ext_status():
    return JSONResponse({"connected": ext_bridge.is_connected()})


@app.get("/api/ext/targets")
async def get_ext_targets():
    return JSONResponse({"success": True, "targets": registry.list_cookie_targets()})


@app.get("/api/jobs/{job_id}/media/{filename}")
async def get_job_media(job_id: str, filename: str):
    """Chrome拡張機能が添付ファイルを取得するためのローカル配信口"""
    job = jobs_db.get(job_id)
    if not job:
        return JSONResponse({"error": "Job not found"}, status_code=404)
    job_dir = Path(job["job_dir"]).resolve()
    safe_name = Path(filename).name
    target = (job_dir / safe_name).resolve()
    if target.parent != job_dir or not target.is_file():
        return JSONResponse({"error": "File not found"}, status_code=404)
    return FileResponse(str(target))


@app.post("/api/auth/sync")
async def sync_cookies(request: Request):
    """Chrome拡張機能から送られてきたCookieを各サイトプラグイン経由で保存"""
    try:
        payload = await request.json()
        sites_payload = payload.get("sites", {})
        counts: Dict[str, int] = {}
        async with httpx.AsyncClient(timeout=15.0) as http:
            for site_id, cookies in sites_payload.items():
                plugin = registry.get(site_id)
                if not plugin or not cookies:
                    continue
                if plugin.manifest.get("auth", {}).get("type") != "cookie":
                    continue
                current = creds_store.get_site(site_id)
                ctx = plugin.build_ctx(http=http, ext=ext_bridge)
                updated = await plugin.save_auth(current, {"cookies": cookies}, ctx)
                creds_store.set_site(site_id, updated)
                counts[site_id] = len(cookies)
        return JSONResponse({"success": True, "counts": counts})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


@app.get("/api/auth/status")
async def get_auth_status():
    """全プラグインの認証準備状態 (login_needs) を返す"""
    ext_ok = ext_bridge.is_connected()
    status_map: Dict[str, Any] = {}
    for site_id, plugin in registry.all().items():
        creds = creds_store.get_site(site_id)
        ctx = plugin.build_ctx(ext=ext_bridge, ext_connected=ext_ok)
        status_map[site_id] = plugin.login_needs(creds, ctx)
    return JSONResponse({"success": True, "extConnected": ext_ok, "sites": status_map})


@app.post("/api/auth/{site_id}")
async def save_site_auth(site_id: str, request: Request):
    """汎用サイト認証情報・ドライバー設定保存＆即時ヘルスチェック"""
    plugin = registry.get(site_id)
    if not plugin:
        return JSONResponse({"success": False, "error": f"未登録のプラグイン: {site_id}"}, status_code=404)

    try:
        payload = await request.json()
        current = creds_store.get_site(site_id)
        ext_ok = ext_bridge.is_connected()

        if set(payload.keys()) == {"driver"}:
            updated = creds_store.update_site(site_id, {"driver": str(payload["driver"]).strip()})
            ctx = plugin.build_ctx(ext=ext_bridge, ext_connected=ext_ok)
            needs = plugin.login_needs(updated, ctx)
            return JSONResponse({
                "success": True,
                "site": site_id,
                "activeDriver": plugin.get_active_driver(updated),
                "health": {"logged_in": needs.get("ready", False), "message": "投稿方式を切り替えました。"},
                "loginNeeds": needs,
            })

        timeout_ms = plugin.manifest.get("timeouts", {}).get("healthcheckMs", 15000)
        async with httpx.AsyncClient(timeout=max(5.0, timeout_ms / 1000.0)) as http:
            ctx = plugin.build_ctx(http=http, ext=ext_bridge, ext_connected=ext_ok)
            updated = await plugin.save_auth(current, payload, ctx)
            if "driver" in payload and str(payload["driver"]).strip():
                updated["driver"] = str(payload["driver"]).strip()
            creds_store.set_site(site_id, updated)
            health = await plugin.healthcheck(updated, ctx)
            if isinstance(health.get("updated_creds"), dict):
                creds_store.set_site(site_id, health.pop("updated_creds"))
        latest = creds_store.get_site(site_id)
        latest_ctx = plugin.build_ctx(ext=ext_bridge, ext_connected=ext_ok)
        return JSONResponse({
            "success": True,
            "site": site_id,
            "activeDriver": plugin.get_active_driver(latest),
            "health": health,
            "loginNeeds": plugin.login_needs(latest, latest_ctx),
        })
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)


@app.delete("/api/auth/{site_id}")
async def delete_site_auth(site_id: str):
    """指定サイトの保存済み認証情報を削除"""
    plugin = registry.get(site_id)
    if not plugin:
        return JSONResponse({"success": False, "error": f"未登録のプラグイン: {site_id}"}, status_code=404)
    creds_store.clear_site(site_id)
    return JSONResponse({"success": True, "site": site_id})


@app.get("/api/healthcheck/{site_id}")
async def check_site_health(site_id: str):
    """汎用サイトログイン状態チェック"""
    plugin = registry.get(site_id)
    if not plugin:
        return JSONResponse({"success": False, "error": f"未登録のプラグイン: {site_id}"}, status_code=404)

    creds = creds_store.get_site(site_id)
    timeout_ms = plugin.manifest.get("timeouts", {}).get("healthcheckMs", 15000)
    try:
        async with httpx.AsyncClient(timeout=max(5.0, timeout_ms / 1000.0)) as http:
            ctx = plugin.build_ctx(http=http, ext=ext_bridge)
            health = await plugin.healthcheck(creds, ctx)
            if isinstance(health.get("updated_creds"), dict):
                creds_store.set_site(site_id, health.pop("updated_creds"))
            return JSONResponse({"success": True, "site": site_id, **health})
    except Exception as e:
        return JSONResponse({"success": False, "logged_in": False, "error": str(e)})


@app.get("/api/options/{site_id}/{action}")
async def get_site_options(site_id: str, action: str):
    """サイト固有フォームの動的オプション（ボード一覧など）を取得"""
    plugin = registry.get(site_id)
    if not plugin:
        return JSONResponse({"success": False, "error": f"未登録のプラグイン: {site_id}"}, status_code=404)
    creds = creds_store.get_site(site_id)
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            ctx = plugin.build_ctx(http=http, ext=ext_bridge)
            options = await plugin.get_options(creds, action, ctx)
        return JSONResponse({"success": True, "options": options})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e), "options": []}, status_code=400)


@app.get("/api/oauth/start/{site_id}")
async def start_oauth(site_id: str):
    """OAuth2 認可URLを生成して返す"""
    plugin = registry.get(site_id)
    if not plugin:
        return JSONResponse({"success": False, "error": f"未登録のプラグイン: {site_id}"}, status_code=404)
    creds = creds_store.get_site(site_id)
    redirect_uri = f"http://{HOST}:{PORT}/api/oauth/callback/{site_id}"
    auth_url = plugin.get_oauth_url(creds, redirect_uri)
    if not auth_url:
        return JSONResponse({"success": False, "error": "OAuth設定（App ID等）を先に保存してください。"}, status_code=400)
    return JSONResponse({"success": True, "auth_url": auth_url, "redirect_uri": redirect_uri})


@app.get("/api/oauth/callback/{site_id}", response_class=HTMLResponse)
async def oauth_callback(site_id: str, code: Optional[str] = None, error: Optional[str] = None):
    """OAuth2 コールバックで code をトークンへ交換し保存"""
    if error or not code:
        return HTMLResponse(f"<h2>認証がキャンセルまたは失敗しました</h2><p>{error or 'code missing'}</p>", status_code=400)

    plugin = registry.get(site_id)
    if not plugin:
        return HTMLResponse("<h2>未登録のプラグインです</h2>", status_code=404)

    creds = creds_store.get_site(site_id)
    redirect_uri = f"http://{HOST}:{PORT}/api/oauth/callback/{site_id}"
    try:
        async with httpx.AsyncClient(timeout=20.0) as http:
            ctx = plugin.build_ctx(http=http, ext=ext_bridge)
            updated = await plugin.handle_oauth_callback(creds, code, redirect_uri, ctx)
        creds_store.set_site(site_id, updated)
        return HTMLResponse(
            f"<html><body style='background:#0f172a;color:#f8fafc;font-family:sans-serif;padding:40px;'>"
            f"<h2>✅ {plugin.name} の認証が完了しました！</h2>"
            f"<p>CrossPost Studio の画面に戻って「再チェック」を押してください。</p>"
            f"<script>if(window.opener){{window.opener.postMessage({{type:'oauth_done',site:'{site_id}'}},'*');}}</script>"
            f"</body></html>"
        )
    except Exception as e:
        return HTMLResponse(f"<h2>❌ トークン交換に失敗しました</h2><pre>{e}</pre>", status_code=400)


@app.post("/api/upload")
async def upload_video(file: UploadFile = File(...)):
    """動画をアップロードして基本情報を解析"""
    job_id = str(uuid.uuid4())[:8]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    input_path = job_dir / (file.filename or "input.mp4")
    with open(input_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    try:
        info = get_media_info(input_path)
        jobs_db[job_id] = {
            "job_id": job_id,
            "job_dir": str(job_dir),
            "media_type": "video",
            "input_file": str(input_path),
            "info": info,
            "converted": {},
            "captions": {},
            "status": "uploaded",
        }
        return JSONResponse({"success": True, "job_id": job_id, "media_type": "video", "info": info})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


@app.post("/api/upload_images")
async def upload_images(files: List[UploadFile] = File(...)):
    """静止画（複数枚）をアップロードしてジョブを作成"""
    if not files:
        return JSONResponse({"success": False, "error": "画像が選択されていません。"}, status_code=400)

    job_id = str(uuid.uuid4())[:8]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    saved: List[Path] = []
    allowed_ext = {".jpg", ".jpeg", ".png", ".gif", ".webp"}
    try:
        for i, f in enumerate(files):
            ext = Path(f.filename or "").suffix.lower()
            if ext not in allowed_ext:
                raise ValueError(f"未対応の画像形式です: {f.filename}")
            dest = job_dir / f"{i + 1:03d}{ext}"
            with open(dest, "wb") as buffer:
                shutil.copyfileobj(f.file, buffer)
            saved.append(dest)
    except Exception as e:
        shutil.rmtree(job_dir, ignore_errors=True)
        return JSONResponse({"success": False, "error": str(e)}, status_code=400)

    jobs_db[job_id] = {
        "job_id": job_id,
        "job_dir": str(job_dir),
        "media_type": "images",
        "images": [str(p) for p in saved],
        "converted": {},
        "captions": {},
        "status": "uploaded",
    }
    total_mb = round(sum(p.stat().st_size for p in saved) / 1048576, 2)
    return JSONResponse({
        "success": True,
        "job_id": job_id,
        "media_type": "images",
        "count": len(saved),
        "total_mb": total_mb,
        "names": [f.filename for f in files],
    })


@app.post("/api/convert/{job_id}")
async def convert_media(job_id: str):
    """動画ジョブ向け高画質ループGIFを生成"""
    job = jobs_db.get(job_id)
    if not job or not job.get("input_file"):
        return JSONResponse({"error": "動画ジョブが見つかりません"}, status_code=404)

    input_path = Path(job["input_file"])
    job_dir = Path(job["job_dir"])
    gif_path = job_dir / "artwork_loop.gif"

    try:
        gif_result = convert_to_loop_gif(input_path, gif_path)
        sample_img_name = f"sample_{job_id}.gif"
        shutil.copy(gif_path, STATIC_DIR / sample_img_name)

        job["converted"]["gif"] = {
            "file_path": str(gif_path),
            "size_mb": gif_result["size_mb"],
            "sample_url": f"/static/{sample_img_name}",
        }
        job["status"] = "converted"
        return JSONResponse({"success": True, "converted": job["converted"]["gif"]})
    except Exception as e:
        return JSONResponse({"success": False, "error": str(e)}, status_code=500)


class InterviewRequest(BaseModel):
    title: str = ""
    work_type: str = "original"
    character: str = ""
    tools: str = ""
    highlights: str = ""
    links: str = ""
    is_r18: bool = False


@app.post("/api/interview/{job_id}")
async def process_interview(job_id: str, req: InterviewRequest):
    """インタビュー回答から登録済みサイト向けキャプションを一括生成"""
    job = jobs_db.get(job_id)
    if not job:
        return JSONResponse({"error": "Job not found"}, status_code=404)

    data = req.model_dump()
    captions = generate_site_captions(data, manifests=registry.list_manifests())
    job["interview"] = data
    job["captions"] = captions
    return JSONResponse({"success": True, "captions": captions})


class PostSubmitRequest(BaseModel):
    site: Optional[str] = None
    sites: Optional[List[str]] = None
    title: str = ""
    caption: str = ""
    tags: List[str] = []
    is_r18: bool = False
    is_original: bool = True
    dry_run: bool = True
    site_options: Dict[str, Dict[str, Any]] = {}
    captions_by_site: Optional[Dict[str, Dict[str, Any]]] = None


@app.post("/api/post/{job_id}")
async def post_to_sites(job_id: str, req: PostSubmitRequest):
    """選択されたプラグイン群へ Safe-Runner で並列一括投稿"""
    job = jobs_db.get(job_id)
    if not job:
        return JSONResponse({"success": False, "error": "ジョブが見つかりません。メディアを読み込み直してください。"}, status_code=404)

    target_ids = list(req.sites or ([] if not req.site else [req.site]))
    if not target_ids:
        return JSONResponse({"success": False, "error": "投稿先サイトを1つ以上選択してください。"}, status_code=400)

    plugins = []
    for sid in target_ids:
        p = registry.get(sid)
        if not p:
            return JSONResponse({"success": False, "error": f"未対応サイト: {sid}"}, status_code=400)
        plugins.append(p)

    try:
        media_bundle = ensure_media_for_plugins(job, plugins, static_dir=STATIC_DIR)
    except Exception as e:
        return JSONResponse({"success": False, "error": f"メディア準備エラー: {e}"}, status_code=500)

    if len(plugins) == 1:
        sid = plugins[0].site_id
        site_cap = (req.captions_by_site or {}).get(sid, {})
        meta = {
            "job_id": job_id,
            "title": site_cap.get("title", req.title),
            "caption": site_cap.get("caption", req.caption),
            "tags": site_cap.get("tags", req.tags),
            "is_r18": req.is_r18,
            "is_original": req.is_original,
            "site_options": req.site_options.get(sid, {}),
        }
        results = await run_fanout_post(
            plugins, creds_store, media_bundle, meta, req.dry_run, ext_bridge=ext_bridge
        )
        single = results[sid]
        if single["success"]:
            return JSONResponse({"success": True, "result": single["result"], "results": results})
        return JSONResponse({"success": False, "error": single["error"], "results": results}, status_code=500)

    async def _run_per_site() -> Dict[str, Any]:
        tasks = []
        for p in plugins:
            sid = p.site_id
            site_cap = (req.captions_by_site or {}).get(sid, {})
            meta = {
                "job_id": job_id,
                "title": site_cap.get("title", req.title),
                "caption": site_cap.get("caption", req.caption),
                "tags": site_cap.get("tags", req.tags),
                "is_r18": req.is_r18,
                "is_original": req.is_original,
                "site_options": req.site_options.get(sid, {}),
            }
            tasks.append(
                run_fanout_post(
                    [p], creds_store, media_bundle, meta, req.dry_run, ext_bridge=ext_bridge
                )
            )
        gathered = await asyncio.gather(*tasks)
        merged: Dict[str, Any] = {}
        for item in gathered:
            merged.update(item)
        return merged

    results = await _run_per_site()
    any_ok = any(v.get("success") for v in results.values())
    return JSONResponse({"success": any_ok, "results": results})
