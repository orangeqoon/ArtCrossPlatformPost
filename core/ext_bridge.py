import asyncio
import json
import logging
import uuid
from typing import Any, Dict, List, Optional, Set
from fastapi import WebSocket

logger = logging.getLogger("crosspost")


class ExtensionBridge:
    """
    Chrome拡張機能との WebSocket 双方向ブリッジ。
    サイト固有の知識を持たず、汎用コマンドの送出と結果待機だけを担当する。
    """

    def __init__(self) -> None:
        self._clients: Set[WebSocket] = set()
        self._pending: Dict[str, asyncio.Future] = {}

    def is_connected(self) -> bool:
        return len(self._clients) > 0

    async def broadcast_targets(self, targets: List[Dict[str, Any]]) -> None:
        for ws in list(self._clients):
            try:
                await ws.send_json({"type": "config_targets", "targets": targets})
            except Exception:
                self._clients.discard(ws)

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        logger.info(f"[ext_bridge] Extension connected (clients={len(self._clients)})")

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)
        logger.info(f"[ext_bridge] Extension disconnected (clients={len(self._clients)})")

    async def handle_message(self, raw_text: str) -> None:
        try:
            msg = json.loads(raw_text)
        except Exception:
            return
        if not isinstance(msg, dict):
            return
        if msg.get("type") == "response":
            req_id = msg.get("request_id")
            fut = self._pending.get(req_id)
            if fut is not None and not fut.done():
                fut.set_result(msg)

    async def execute_task(
        self,
        action: str,
        payload: Dict[str, Any],
        timeout: float = 90.0,
    ) -> Dict[str, Any]:
        if not self._clients:
            raise RuntimeError(
                "Chrome拡張機能が接続されていません。Chromeを起動し拡張機能を有効にしてください。"
            )

        ws = next(iter(self._clients))
        req_id = uuid.uuid4().hex[:12]
        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[req_id] = fut

        try:
            await ws.send_json({
                "type": "command",
                "request_id": req_id,
                "action": action,
                "payload": payload,
            })
            res = await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError as e:
            raise TimeoutError(f"Chrome拡張タスク '{action}' がタイムアウトしました ({timeout:.0f}秒)") from e
        finally:
            self._pending.pop(req_id, None)

        if not res.get("ok"):
            raise RuntimeError(res.get("error") or f"拡張タスク '{action}' に失敗しました")
        return res.get("data") or {}
