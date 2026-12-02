import asyncio
import json

import pytest
import websockets

from sorare_bot.cable import execute_frame, identifier, parse_frame, stream


def test_parse_frame_kinds():
    ident = identifier("OnListing")
    data = {"anyCardWasUpdated": {"eventType": "offer_event_opened"}}
    assert parse_frame('{"type":"welcome"}') == ("welcome", None, None)
    assert parse_frame('{"type":"ping","message":1}')[0] == "ping"
    assert parse_frame(json.dumps({"type": "confirm_subscription", "identifier": ident})) == (
        "confirm",
        "OnListing",
        None,
    )
    assert parse_frame(json.dumps({"type": "reject_subscription", "identifier": ident}))[:2] == (
        "reject",
        "OnListing",
    )
    assert parse_frame(json.dumps({"identifier": ident, "message": {"result": {"data": data}, "more": True}})) == (
        "data",
        "OnListing",
        data,
    )
    assert (
        parse_frame(json.dumps({"identifier": ident, "message": {"result": {"data": None}, "more": True}}))[0]
        == "other"
    )
    errs = [{"message": "depth"}]
    assert parse_frame(json.dumps({"identifier": ident, "message": {"result": {"errors": errs}}})) == (
        "error",
        "OnListing",
        errs,
    )


def test_execute_frame_shape():
    f = json.loads(execute_frame("OnListing", "subscription OnListing { x }"))
    assert f["command"] == "message"
    assert json.loads(f["identifier"]) == {"channel": "GraphqlChannel", "channelId": "OnListing"}
    assert json.loads(f["data"]) == {
        "query": "subscription OnListing { x }",
        "variables": {},
        "operationName": "OnListing",
        "action": "execute",
    }


def _ws_url(server) -> str:
    host, port = server.sockets[0].getsockname()[:2]
    return f"ws://[{host}]:{port}" if ":" in host else f"ws://{host}:{port}"


def test_stream_yields_data_after_confirm():
    payload = {"anyCardWasUpdated": {"eventType": "offer_event_opened"}}

    async def run_test():
        async def handler(ws):
            await ws.send(json.dumps({"type": "welcome"}))
            async for raw in ws:
                frame = json.loads(raw)
                cmd = frame.get("command")
                ident = frame.get("identifier")
                if cmd == "subscribe":
                    await ws.send(json.dumps({"type": "confirm_subscription", "identifier": ident}))
                elif cmd == "message":
                    await ws.send(
                        json.dumps({"identifier": ident, "message": {"result": {"data": payload}, "more": True}})
                    )

        async with websockets.serve(handler, "localhost", 0) as server:
            url = _ws_url(server)

            async def take_one():
                async for item in stream({"OnListing": "subscription OnListing { x }"}, url=url):
                    return item

            name, data = await asyncio.wait_for(take_one(), timeout=2.0)
            assert name == "OnListing"
            assert data == payload

    asyncio.run(run_test())


def test_stream_reconnects_when_no_data():
    async def run_test():
        connections = 0

        async def handler(ws):
            nonlocal connections
            connections += 1
            await ws.send(json.dumps({"type": "welcome"}))
            try:
                while True:
                    await asyncio.sleep(0.05)
                    await ws.send(json.dumps({"type": "ping", "message": 1}))
            except websockets.ConnectionClosed:
                pass

        async with websockets.serve(handler, "localhost", 0) as server:
            url = _ws_url(server)

            async def consume():
                async for _ in stream(
                    {"OnListing": "subscription OnListing { x }"},
                    url=url,
                    idle_timeout=0.3,
                    min_backoff=0.01,
                ):
                    pass

            with pytest.raises(TimeoutError):
                await asyncio.wait_for(consume(), timeout=1.5)

        assert connections >= 2

    asyncio.run(run_test())


def test_stream_reconnects_when_one_feed_is_silent():
    offer_payload = {"tokenOfferWasUpdated": {"status": "opened"}}

    async def run_test():
        connections = 0

        async def handler(ws):
            nonlocal connections
            connections += 1
            await ws.send(json.dumps({"type": "welcome"}))

            async def send_offers(ident: str):
                try:
                    while True:
                        await asyncio.sleep(0.05)
                        await ws.send(
                            json.dumps(
                                {
                                    "identifier": ident,
                                    "message": {"result": {"data": offer_payload}, "more": True},
                                }
                            )
                        )
                except websockets.ConnectionClosed:
                    pass

            sender_task = None
            try:
                async for raw in ws:
                    frame = json.loads(raw)
                    cmd = frame.get("command")
                    ident = frame.get("identifier")
                    if cmd == "subscribe":
                        await ws.send(json.dumps({"type": "confirm_subscription", "identifier": ident}))
                    elif cmd == "message" and json.loads(ident).get("channelId") == "OnOffer":
                        if sender_task is None:
                            sender_task = asyncio.create_task(send_offers(ident))
            except websockets.ConnectionClosed:
                pass
            finally:
                if sender_task is not None:
                    sender_task.cancel()

        async with websockets.serve(handler, "localhost", 0) as server:
            url = _ws_url(server)

            async def consume():
                async for _ in stream(
                    {
                        "OnListing": "subscription OnListing { x }",
                        "OnOffer": "subscription OnOffer { y }",
                    },
                    url=url,
                    idle_timeout=0.3,
                    min_backoff=0.01,
                ):
                    pass

            with pytest.raises(TimeoutError):
                await asyncio.wait_for(consume(), timeout=1.5)

        assert connections >= 2

    asyncio.run(run_test())
