import asyncio
from contextlib import suppress
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect

from scryer.schemas.market import (
    CandleInterval,
    ErrorResponse,
    InstrumentsResponse,
    MarketCandlesResponse,
)
from scryer.services.market_repo import MarketRepo
from scryer.services.ws_hub import MarketWsHub

router = APIRouter(tags=["market"])


class ScryerApiError(Exception):
    def __init__(
        self,
        status_code: int,
        error_code: str,
        meta: dict[str, Any] | None = None,
        *,
        clear_auth_cookie: bool = False,
    ) -> None:
        self.status_code = status_code
        self.error_code = error_code
        self.meta: dict[str, Any] = meta if meta is not None else {}
        self.clear_auth_cookie = clear_auth_cookie
        super().__init__(error_code)


@router.get(
    "/api/v1/market/instruments",
    response_model=InstrumentsResponse,
    responses={500: {"model": ErrorResponse}},
)
async def list_market_instruments(request: Request) -> InstrumentsResponse:
    repo: MarketRepo = request.app.state.market_repo
    instruments = await repo.list_instruments(active_only=True)
    return InstrumentsResponse(instruments=instruments)


@router.get(
    "/api/v1/market/{symbol}/candles",
    response_model=MarketCandlesResponse,
    responses={
        404: {"model": ErrorResponse},
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def get_market_candles(
    symbol: str,
    request: Request,
    interval: Annotated[CandleInterval, Query()] = "1m",
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> MarketCandlesResponse:
    normalized_symbol = symbol.strip().upper()
    repo: MarketRepo = request.app.state.market_repo
    instrument = await repo.get_instrument(normalized_symbol)
    if instrument is None:
        raise ScryerApiError(
            status_code=404,
            error_code="ERR_INSTRUMENT_NOT_FOUND",
            meta={"symbol": normalized_symbol},
        )
    candles = await repo.get_candles(
        symbol=normalized_symbol,
        interval=interval,
        limit=limit,
    )
    return MarketCandlesResponse(
        symbol=normalized_symbol,
        interval=interval,
        candles=candles,
    )


@router.websocket("/ws/market/{symbol}")
async def market_websocket(websocket: WebSocket, symbol: str) -> None:
    normalized_symbol = symbol.strip().upper()
    repo: MarketRepo = websocket.app.state.market_repo
    hub: MarketWsHub = websocket.app.state.ws_hub
    stop_event: asyncio.Event | None = getattr(websocket.app.state, "stop_event", None)

    instrument = await repo.get_instrument(normalized_symbol)
    if instrument is None:
        await websocket.accept()
        await websocket.close(code=1008, reason="ERR_INSTRUMENT_NOT_FOUND")
        return

    queue = hub.register(normalized_symbol)
    try:
        await websocket.accept()
    except Exception:
        hub.unregister(normalized_symbol, queue)
        raise

    async def _sender() -> None:
        while True:
            payload = await queue.get()
            await websocket.send_text(payload)

    async def _receiver() -> None:
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            return

    async def _wait_stop(event: asyncio.Event) -> None:
        await event.wait()

    tasks: set[asyncio.Task[None]] = {
        asyncio.create_task(_sender(), name=f"ws-sender-{normalized_symbol}"),
        asyncio.create_task(_receiver(), name=f"ws-receiver-{normalized_symbol}"),
    }
    if stop_event is not None:
        tasks.add(asyncio.create_task(_wait_stop(stop_event), name="ws-stop-wait"))

    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        for task in done:
            with suppress(WebSocketDisconnect, asyncio.CancelledError, RuntimeError):
                task.result()
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
                with suppress(Exception):
                    await task
        hub.unregister(normalized_symbol, queue)
