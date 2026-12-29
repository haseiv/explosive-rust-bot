#!/usr/bin/env python3
"""
Асинхронный WebRCON-клиент для Rust Dedicated Server (aiohttp).
Поддерживает:
- безопасный автономный режим (если RCON_HOST / RCON_PASSWORD не заданы — не спамит консоль);
- экспоненциальный backoff переподключения (5с -> 15с -> 30с -> 60с) без спама в логи хостинга;
- параллельные запросы команд с сопоставлением Identifier;
- фоновое прослушивание логов сервера (репорты, подключения, админ-события).
"""

import asyncio
import json
import logging
from typing import Awaitable, Callable, Dict, Optional

import aiohttp

log = logging.getLogger("explosive.rcon")


class AsyncRustRcon:
    def __init__(
        self,
        host: str,
        port: int,
        password: str,
        on_log_message: Optional[Callable[[str, str], Awaitable[None]]] = None,
        enabled: bool = True,
    ):
        self.host = host.strip()
        self.port = port
        self.password = password.strip()
        self.enabled = bool(enabled and self.host and self.password and self.password != "YOUR_RCON_PASSWORD")
        self.url = f"ws://{self.host}:{self.port}/{self.password}"
        self.on_log_message = on_log_message

        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._pending: Dict[int, asyncio.Future] = {}
        self._next_id = 1000
        self._reader_task: Optional[asyncio.Task] = None
        self._connected_event = asyncio.Event()
        self._closing = False

    @property
    def is_connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def start(self) -> None:
        if not self.enabled:
            log.info(
                "WebRCON не настроен (укажите RCON_HOST и RCON_PASSWORD, когда перенесёте Rust на VPS). "
                "Все Discord-функции (/setup_server, логи, тикеты, заявки) работают автономно."
            )
            return

        self._closing = False
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        if self._reader_task is None or self._reader_task.done():
            self._reader_task = asyncio.create_task(self._connection_loop())

    async def stop(self) -> None:
        self._closing = True
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session and not self._session.closed:
            await self._session.close()
        self._connected_event.clear()

    async def _connection_loop(self) -> None:
        backoff = 5.0
        offline_logged = False

        while not self._closing:
            try:
                assert self._session is not None
                async with self._session.ws_connect(self.url, heartbeat=25.0, timeout=10.0) as ws:
                    self._ws = ws
                    self._connected_event.set()
                    backoff = 5.0
                    offline_logged = False
                    log.info("WebRCON подключён: %s:%s", self.host, self.port)

                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            await self._handle_payload(msg.data)
                        elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.ERROR):
                            break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                if not offline_logged:
                    log.warning("WebRCON недоступен (%s:%s): %s — повторные попытки в фоне.", self.host, self.port, exc)
                    offline_logged = True
            finally:
                self._connected_event.clear()
                self._ws = None
                for fut in list(self._pending.values()):
                    if not fut.done():
                        fut.set_exception(ConnectionError("Соединение с WebRCON прервано"))
                self._pending.clear()

            if not self._closing:
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2.0, 60.0)

    async def _handle_payload(self, raw: str) -> None:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return

        ident = data.get("Identifier", 0)
        message = str(data.get("Message", ""))
        msg_type = str(data.get("Type", "Generic"))

        if ident in self._pending:
            fut = self._pending.pop(ident)
            if not fut.done():
                fut.set_result(message)
            return

        if self.on_log_message and message:
            try:
                await self.on_log_message(msg_type, message)
            except Exception as exc:
                log.exception("Ошибка обработчика логов RCON: %s", exc)

    async def command(self, cmd: str, timeout: float = 8.0) -> str:
        if not self.enabled:
            raise ConnectionError("WebRCON ещё не подключён (укажите публичный RCON_HOST и RCON_PASSWORD в переменных хостинга).")

        if not self.is_connected:
            try:
                await asyncio.wait_for(self._connected_event.wait(), timeout=min(4.0, timeout))
            except asyncio.TimeoutError:
                raise ConnectionError("Игровой сервер сейчас оффлайн или WebRCON недоступен.")

        assert self._ws is not None
        self._next_id += 1
        if self._next_id > 900000:
            self._next_id = 1000
        ident = self._next_id

        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        self._pending[ident] = fut

        payload = json.dumps({"Identifier": ident, "Message": cmd, "Name": "ExplosiveDiscordBot"})
        await self._ws.send_str(payload)

        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError:
            self._pending.pop(ident, None)
            raise TimeoutError(f"Таймаут ответа WebRCON на команду: {cmd}")

    async def get_server_info(self) -> Optional[dict]:
        if not self.enabled or not self.is_connected:
            return None
        try:
            raw = await self.command("serverinfo", timeout=5.0)
            return json.loads(raw)
        except Exception:
            return None

    async def get_players(self) -> list:
        if not self.enabled or not self.is_connected:
            return []
        try:
            raw = await self.command("playerlist", timeout=5.0)
            data = json.loads(raw)
            return data if isinstance(data, list) else []
        except Exception:
            return []
