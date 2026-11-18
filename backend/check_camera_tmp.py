import asyncio
import json
import time

import websockets


async def main():
    async with websockets.connect("ws://127.0.0.1:8765/ws") as ws:
        await asyncio.wait_for(ws.recv(), 5)
        message = {
            "v": 1, "type": "command", "id": f"cam-{int(time.time() * 1000)}",
            "topic": "vision.toggle", "ts": time.time(), "data": {"on": True},
        }
        await ws.send(json.dumps(message))
        end = time.monotonic() + 30
        while time.monotonic() < end:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 2))
            except asyncio.TimeoutError:
                continue
            if msg.get("topic") == "camera.state":
                print("event", msg.get("data"))
                if msg.get("data", {}).get("state") in {"error", "running"}:
                    break


asyncio.run(main())
