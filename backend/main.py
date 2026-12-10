"""FastAPI entrypoint: REST + SSE API, static dashboard, and background simulation loops."""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator, Optional

from fastapi import Body, FastAPI, HTTPException, Path, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend.agents.base import verify_gemini_key
from backend.agents.coordinator_agent import (
    propose_plan_for_order,
    propose_plans_for_pending_orders,
    reject_and_repropose_order,
    run_coordinator_cycle,
)
from backend.agents.hazard_agent import (
    assess_weather_status,
    check_live_weather_and_assess,
    mark_weather_unavailable,
    trigger_bridge_collapse,
    trigger_flood_hazard,
)
from backend.agents.intake_agent import process_sos_message
from backend.config import CORS_ALLOW_ORIGINS, FRONTEND_DIR, PORT, SIM_TICK_SECONDS, reload_env
from backend.models import (
    BridgeCollapseRequest,
    FloodTriggerRequest,
    MedicalUrgency,
    ModeToggleRequest,
    OrderStatus,
    SOSSubmitRequest,
    VehicleStatus,
    WeatherReportRequest,
)
from backend.services.weather import build_weather_status
from backend.world.state import world

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("reliefswarm")

ORDER_ID_PATTERN = r"^[A-Za-z0-9_-]+$"

_dispatch_lock = asyncio.Lock()
_coordinator_wakeup = asyncio.Event()


async def _simulation_loop() -> None:
    while True:
        await asyncio.sleep(SIM_TICK_SECONDS)
        _changed, completed = world.tick_vehicles(SIM_TICK_SECONDS)
        if completed > 0:
            _coordinator_wakeup.set()


async def _auto_coordinator_loop() -> None:
    """Automatically run the Coordinator loop when approved pending orders and idle vehicles exist."""
    while True:
        try:
            await asyncio.wait_for(_coordinator_wakeup.wait(), timeout=3.5)
        except TimeoutError:
            pass
        _coordinator_wakeup.clear()

        if _dispatch_lock.locked():
            continue

        with world._lock:
            has_approved_pending = any(
                o.status in (OrderStatus.PENDING, OrderStatus.BLOCKED)
                and o.approval_status == "approved"
                for o in world.orders.values()
            )
            has_critical_approved = any(
                o.status in (OrderStatus.PENDING, OrderStatus.BLOCKED)
                and o.approval_status == "approved"
                and o.medical_urgency == MedicalUrgency.CRITICAL
                for o in world.orders.values()
            )
            has_idle = any(v.status == VehicleStatus.IDLE for v in world.vehicles.values())
            has_unproposed_approval = any(
                o.status == OrderStatus.PENDING
                and o.approval_status == "pending_approval"
                and not o.proposed_vehicle_id
                for o in world.orders.values()
            )

        if has_approved_pending and (has_idle or has_critical_approved):
            async with _dispatch_lock:
                await asyncio.to_thread(run_coordinator_cycle)
        elif has_unproposed_approval and has_idle:
            await asyncio.to_thread(propose_plans_for_pending_orders)


async def _weather_poll_loop() -> None:
    """Refresh live Open-Meteo Bengaluru rainfall on startup and every 5 minutes."""
    while True:
        try:
            await check_live_weather_and_assess()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Open-Meteo weather fetch failed: %s", exc)
            mark_weather_unavailable()
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    reload_env()
    await asyncio.to_thread(verify_gemini_key)
    sim_task = asyncio.create_task(_simulation_loop())
    coord_task = asyncio.create_task(_auto_coordinator_loop())
    weather_task = asyncio.create_task(_weather_poll_loop())
    try:
        yield
    finally:
        for t in (sim_task, coord_task, weather_task):
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass


app = FastAPI(title="ReliefSwarm", version="0.5.0", lifespan=lifespan)

# Lets the static frontend on Vercel call this API (incl. the CORS preflight that used to 405).
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOW_ORIGINS,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Compress JSON snapshots (~60 KB -> ~8 KB). Starlette never buffers text/event-stream responses.
app.add_middleware(GZipMiddleware, minimum_size=1024)

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' https://unpkg.com",
        "style-src 'self' 'unsafe-inline' https://unpkg.com https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data: https://server.arcgisonline.com https://unpkg.com",
        "connect-src 'self' https://api.open-meteo.com",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    ]
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    """Attach security headers to every response, a CSP to HTML, and cache rules to static files."""
    response = await call_next(request)
    for name, value in SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=300"
    elif request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict:
    return {
        "status": "ok",
        "city": world.city,
        "nodes": len(world.nodes),
        "state_version": world.state_version,
        "gemini_status": world.gemini_status_label,
        "auto_mode": world.auto_mode,
    }


@app.get("/api/world")
async def get_world() -> dict:
    return world.snapshot()


@app.get("/api/stream")
async def stream_world() -> StreamingResponse:
    async def event_generator() -> AsyncGenerator[str, None]:
        last_version = -1
        keepalive_ticks = 0
        while True:
            cur_version = world.state_version
            if cur_version != last_version:
                last_version = cur_version
                keepalive_ticks = 0
                yield f"data: {world.snapshot_json()}\n\n"
            else:
                keepalive_ticks += 1
                if keepalive_ticks >= 40:
                    keepalive_ticks = 0
                    yield ": keepalive\n\n"
            await asyncio.sleep(0.25)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/reset")
async def reset_world() -> dict:
    _coordinator_wakeup.clear()
    world.load_seed()
    try:
        await check_live_weather_and_assess()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Weather refresh after reset failed: %s", exc)
        mark_weather_unavailable()
    return world.snapshot()


@app.post("/api/orders/seed")
async def seed_orders() -> dict:
    created = world.seed_camp_orders()
    if created:
        if world.auto_mode:
            _coordinator_wakeup.set()
        else:
            await asyncio.to_thread(propose_plans_for_pending_orders)
    return {"created": len(created), "world": world.snapshot()}


@app.post("/api/coordinator/run")
async def run_coordinator() -> dict:
    if _dispatch_lock.locked():
        return {"busy": True, "dispatched": [], "world": world.snapshot()}
    async with _dispatch_lock:
        if not any(
            o.status in (OrderStatus.PENDING, OrderStatus.BLOCKED)
            for o in world.orders.values()
        ):
            world.seed_camp_orders()
        if not world.auto_mode:
            await asyncio.to_thread(propose_plans_for_pending_orders)
        results = await asyncio.to_thread(run_coordinator_cycle)
        return {"dispatched": results, "world": world.snapshot()}


@app.post("/api/settings/mode")
async def set_mode(req: ModeToggleRequest) -> dict:
    world.set_auto_mode(req.auto_mode)
    if req.auto_mode:
        _coordinator_wakeup.set()
    else:
        await asyncio.to_thread(propose_plans_for_pending_orders)
    return {"auto_mode": world.auto_mode, "world": world.snapshot()}


@app.post("/api/orders/{order_id}/accept")
async def accept_order(order_id: str = Path(max_length=64, pattern=ORDER_ID_PATTERN)) -> dict:
    order = world.accept_order(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found or already closed")
    _coordinator_wakeup.set()
    return {"accepted": True, "order_id": order.id, "world": world.snapshot()}


@app.post("/api/orders/{order_id}/reject")
async def reject_order(order_id: str = Path(max_length=64, pattern=ORDER_ID_PATTERN)) -> dict:
    res = await asyncio.to_thread(reject_and_repropose_order, order_id)
    if not res:
        raise HTTPException(status_code=404, detail="Order not found or already in transit/delivered")
    return {"rejected": True, "kept_pending": True, **res, "world": world.snapshot()}


@app.post("/api/sos")
async def submit_sos(req: SOSSubmitRequest) -> dict:
    res = await asyncio.to_thread(process_sos_message, req.message)
    if not res.get("created"):
        raise HTTPException(status_code=400, detail=res.get("error", "Invalid SOS message"))
    if world.auto_mode:
        _coordinator_wakeup.set()
    else:
        await asyncio.to_thread(propose_plan_for_order, res["order_id"])
    return {"sos": res, "world": world.snapshot()}


@app.api_route("/api/weather/check", methods=["GET", "POST"])
async def check_weather(report: Optional[WeatherReportRequest] = Body(default=None)) -> dict:
    """POST a browser Open-Meteo reading, or GET/POST with no body to have the backend fetch it."""
    if report is not None:
        weather = build_weather_status(
            temperature_c=report.temperature_c,
            precipitation_mm=report.precipitation_mm,
            rain_mm=report.rain_mm,
            wind_speed_kmh=report.wind_speed_kmh,
            weather_code=report.weather_code,
        )
        res = await asyncio.to_thread(assess_weather_status, weather, "Browser Open-Meteo")
        return {"ok": True, "result": res, "world": world.snapshot()}

    try:
        res = await check_live_weather_and_assess()
        return {"ok": True, "result": res, "world": world.snapshot()}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Manual weather check failed: %s", exc)
        mark_weather_unavailable()
        return {"ok": False, "error": "Weather unavailable", "world": world.snapshot()}


@app.post("/api/triggers/flood")
async def api_trigger_flood(req: Optional[FloodTriggerRequest] = Body(default=None)) -> dict:
    r = req or FloodTriggerRequest()
    result = await asyncio.to_thread(trigger_flood_hazard, r.area, r.lat, r.lng, r.radius_m)
    if world.auto_mode:
        _coordinator_wakeup.set()
    return {"trigger": result, "world": world.snapshot()}


@app.post("/api/triggers/collapse-bridge")
async def api_collapse_bridge(req: Optional[BridgeCollapseRequest] = Body(default=None)) -> dict:
    r = req or BridgeCollapseRequest()
    result = await asyncio.to_thread(trigger_bridge_collapse, r.edge_id)
    if world.auto_mode:
        _coordinator_wakeup.set()
    return {"trigger": result, "world": world.snapshot()}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host="0.0.0.0", port=PORT)
