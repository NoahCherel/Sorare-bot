"""Client ActionCable asynchrone pour le flux GraphQL websocket de Sorare."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import websockets

WS_URL = "wss://ws.sorare.com/cable"

logger = logging.getLogger(__name__)


def identifier(name: str) -> str:
    """Construit l'identifiant JSON ActionCable pour un abonnement GraphqlChannel."""
    return json.dumps({"channel": "GraphqlChannel", "channelId": name})


def subscribe_frame(name: str) -> str:
    """Construit la trame ActionCable d'abonnement au canal."""
    return json.dumps({"command": "subscribe", "identifier": identifier(name)})


def execute_frame(name: str, query: str) -> str:
    """Construit la trame ActionCable d'exécution d'une subscription GraphQL."""
    return json.dumps(
        {
            "command": "message",
            "identifier": identifier(name),
            "data": json.dumps(
                {
                    "query": query,
                    "variables": {},
                    "operationName": name,
                    "action": "execute",
                }
            ),
        }
    )


def _extract_name(raw_identifier: Any) -> str | None:
    if not isinstance(raw_identifier, str):
        return None
    try:
        parsed = json.loads(raw_identifier)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, dict):
        channel_id = parsed.get("channelId")
        return channel_id if isinstance(channel_id, str) else None
    return None


def parse_frame(frame: str) -> tuple[str, str | None, Any]:
    """Analyse une trame JSON ActionCable en (kind, name, payload)."""
    try:
        msg = json.loads(frame)
    except json.JSONDecodeError:
        return ("other", None, frame)

    if not isinstance(msg, dict):
        return ("other", None, msg)

    msg_type = msg.get("type")
    name = _extract_name(msg.get("identifier"))

    if msg_type == "welcome":
        return ("welcome", None, None)
    if msg_type == "ping":
        return ("ping", None, msg.get("message"))
    if msg_type == "confirm_subscription":
        return ("confirm", name, None)
    if msg_type == "reject_subscription":
        return ("reject", name, msg.get("message"))

    body = msg.get("message")
    if isinstance(body, dict) and isinstance(body.get("result"), dict):
        result = body["result"]
        if result.get("errors"):
            return ("error", name, result["errors"])
        if result.get("data") is not None:
            return ("data", name, result["data"])

    return ("other", name, msg)


async def stream(
    subscriptions: dict[str, str],
    *,
    api_key: str | None = None,
    url: str = WS_URL,
    idle_timeout: float = 300,
    min_backoff: float = 5,
) -> AsyncIterator[tuple[str, dict]]:
    """Itère sans fin sur (name, result.data) avec reconnexion et watchdog sur les données."""
    backoff = min_backoff
    headers = {"APIKEY": api_key} if api_key else None
    loop = asyncio.get_running_loop()

    while True:
        try:
            async with websockets.connect(
                url,
                subprotocols=["actioncable-v1-json"],
                additional_headers=headers,
            ) as ws:
                for name in subscriptions:
                    await ws.send(subscribe_frame(name))

                last_data = {name: loop.time() for name in subscriptions}

                while True:
                    if last_data:
                        oldest = min(last_data.values())
                        remaining = idle_timeout - (loop.time() - oldest)
                        if remaining <= 0:
                            raise TimeoutError(f"Aucune donnée reçue depuis {idle_timeout} s")
                        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                    else:
                        raw = await ws.recv()
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="replace")

                    kind, name, payload = parse_frame(raw)

                    if kind == "confirm" and name in subscriptions:
                        await ws.send(execute_frame(name, subscriptions[name]))
                    elif kind == "reject":
                        logger.warning("Abonnement rejeté (%s): %r", name, payload)
                    elif kind == "error":
                        logger.error("Erreur GraphQL (%s): %r", name, payload)
                    elif kind == "data" and name is not None:
                        if name in last_data:
                            last_data[name] = loop.time()
                        backoff = min_backoff
                        yield (name, payload)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Déconnexion websocket (%s), reconnexion dans %.2f s", exc, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60.0)
