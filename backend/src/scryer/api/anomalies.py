import asyncio
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect

from scryer.schemas.anomaly import AnomalyListResponse, AnomalySeverity
from scryer.schemas.market import ErrorResponse
from scryer.services.anomaly_repo import AnomalyRepo
from scryer.services.anomaly_ws_hub import AnomalyWsHub

router = APIRouter(tags=["anomalies"])


@router.get(
    "/api/v1/anomalies",
    response_model=AnomalyListResponse,
    responses={
        422: {"model": ErrorResponse},
        500: {"model": ErrorResponse},
    },
)
async def list_anomalies(
    request: Request,
    symbol: Annotated[str | None, Query()] = None,
    severity: Annotated[AnomalySeverity | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AnomalyListResponse:
    normalized_symbol: str | None = None
    if symbol is not None:
        stripped = symbol.strip().upper()
        if stripped:
            normalized_symbol = stripped

    repo: AnomalyRepo = request.app.state.anomaly_repo
    anomalies = await repo.list_anomalies(
        symbol=normalized_symbol,
        severity=severity,
        limit=limit,
    )
    return AnomalyListResponse(anomalies=anomalies)


@router.websocket("/ws/anomalies")
async def anomalies_websocket(websocket: WebSocket) -> None:
    hub: AnomalyWsHub = websocket.app.state.anomaly_ws_hub
    stop_event: asyncio.Event | None = getattr(websocket.app.state, "stop_event", None)

    queue = hub.register()
    try:
        await websocket.accept()
    except Exception:
        hub.unregister(queue)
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
        asyncio.create_task(_sender(), name="ws-anomalies-sender"),
        asyncio.create_task(_receiver(), name="ws-anomalies-receiver"),
    }
    if stop_event is not None:
        tasks.add(asyncio.create_task(_wait_stop(stop_event), name="ws-anomalies-stop-wait"))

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
        hub.unregister(queue)
