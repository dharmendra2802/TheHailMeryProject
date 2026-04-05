import json
import asyncio
from typing import List, Dict, Any
from pathlib import Path
import time
from uuid import uuid4
import aiofiles

from config import SUBSCRIPTIONS_FILE


class Storage:
    def __init__(self, path: str = SUBSCRIPTIONS_FILE):
        self.path = Path(path)
        self._lock = asyncio.Lock()

    async def _read_all(self) -> List[Dict[str, Any]]:
        async with self._lock:
            if not self.path.exists():
                return []
            async with aiofiles.open(self.path, "r", encoding="utf-8") as f:
                text = await f.read()
                if not text.strip():
                    return []
                return json.loads(text)

    async def _write_all(self, data: List[Dict[str, Any]]):
        async with self._lock:
            async with aiofiles.open(self.path, "w", encoding="utf-8") as f:
                await f.write(json.dumps(data, indent=2))

    async def list_subscriptions(self) -> List[Dict[str, Any]]:
        return await self._read_all()

    async def add_subscription(self, chat_id: int, movie: str, site: str = None, format: str = None,
                               date: str = None, theater: str = None, interval_seconds: int = None,
                               latitude: float = None, longitude: float = None, city: str = None) -> Dict[str, Any]:
        data = await self._read_all()
        sub = {
            "id": f"sub_{uuid4().hex[:8]}",
            "chat_id": chat_id,
            "site": site or "bookmyshow",
            "movie": movie,
            "format": format,
            "date": date,
            "theater": theater,
            "latitude": latitude,
            "longitude": longitude,
            "city": city,
            "interval_seconds": interval_seconds,
            "created_at": int(time.time()),
            "last_checked": None,
            "status": "active",
        }
        data.append(sub)
        await self._write_all(data)
        return sub

    async def remove_subscription(self, sub_id: str) -> bool:
        data = await self._read_all()
        new = [s for s in data if s.get("id") != sub_id]
        if len(new) == len(data):
            return False
        await self._write_all(new)
        return True

    async def update_last_checked(self, sub_id: str):
        data = await self._read_all()
        for s in data:
            if s.get("id") == sub_id:
                s["last_checked"] = int(time.time())
        await self._write_all(data)

    async def mark_notified(self, sub_id: str):
        data = await self._read_all()
        for s in data:
            if s.get("id") == sub_id:
                s["status"] = "notified"
                s["last_checked"] = int(time.time())
        await self._write_all(data)
