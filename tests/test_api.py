"""HTTP API: endpoints, validation, CORS and security headers."""
from __future__ import annotations


def test_health(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok" and body["nodes"] == 32
    assert body["gemini_status"] == "Fallback"


def test_world_snapshot_shape(client):
    body = client.get("/api/world").json()
    for key in ("nodes", "edges", "warehouses", "vehicles", "camps", "orders", "events", "impact", "weather"):
        assert key in body
    assert len(body["camps"]) == 8 and len(body["vehicles"]) == 6


def test_index_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "ReliefSwarm" in res.text


def test_seed_and_dispatch(client):
    assert client.post("/api/orders/seed").json()["created"] == 8
    res = client.post("/api/coordinator/run").json()
    assert res["dispatched"]
    assert res["world"]["impact"]["in_transit"] >= 1


def test_sos_submit_and_validation(client):
    ok = client.post("/api/sos", json={"message": "Hebbal 40 people need water"})
    assert ok.status_code == 200
    assert ok.json()["sos"]["people"] == 40
    assert client.post("/api/sos", json={"message": "   "}).status_code in (400, 422)
    assert client.post("/api/sos", json={}).status_code == 422
    assert client.post("/api/sos", json={"message": "x" * 5000}).status_code == 422


def test_approve_mode_accept_and_reject(client):
    client.post("/api/settings/mode", json={"auto_mode": False})
    world = client.post("/api/orders/seed").json()["world"]
    pending = [o for o in world["orders"] if o["approval_status"] == "pending_approval"]
    assert pending
    first, second = pending[0]["id"], pending[1]["id"]
    assert client.post(f"/api/orders/{first}/accept").json()["accepted"] is True
    assert client.post(f"/api/orders/{second}/reject").json()["rejected"] is True
    assert client.post("/api/orders/does-not-exist/accept").status_code == 404


def test_mode_toggle(client):
    assert client.post("/api/settings/mode", json={"auto_mode": False}).json()["auto_mode"] is False
    assert client.post("/api/settings/mode", json={"auto_mode": True}).json()["auto_mode"] is True
    assert client.post("/api/settings/mode", json={"auto_mode": "maybe"}).status_code == 422


def test_weather_report_from_browser(client):
    payload = {"temperature_c": 27.5, "precipitation_mm": 0.0, "rain_mm": 0.0, "wind_speed_kmh": 9.0, "weather_code": 2}
    res = client.post("/api/weather/check", json=payload)
    assert res.status_code == 200 and res.json()["ok"] is True
    assert res.json()["world"]["weather"]["temperature_c"] == 27.5


def test_weather_check_get_and_empty_post(client):
    assert client.get("/api/weather/check").status_code == 200
    assert client.post("/api/weather/check").status_code == 200


def test_triggers_and_reset(client):
    client.post("/api/coordinator/run")
    assert client.post("/api/triggers/flood").status_code == 200
    assert client.post("/api/triggers/collapse-bridge").status_code == 200
    reset = client.post("/api/reset").json()
    assert reset["orders"] == [] and reset["hazards"] == []


def test_flood_trigger_validates_coordinates(client):
    assert client.post("/api/triggers/flood", json={"lat": 500, "lng": 77.6}).status_code == 422


def test_cors_preflight(client):
    res = client.options(
        "/api/weather/check",
        headers={"Origin": "https://example.vercel.app", "Access-Control-Request-Method": "POST"},
    )
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] in ("*", "https://example.vercel.app")


def test_security_headers(client):
    res = client.get("/api/health")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"
    assert "referrer-policy" in res.headers
    assert "content-security-policy" in client.get("/").headers


def test_large_responses_are_gzipped(client):
    res = client.get("/api/world", headers={"Accept-Encoding": "gzip"})
    assert res.headers.get("content-encoding") == "gzip"
