"""Agent behaviour with the rule-based fallback (no Gemini key)."""
from __future__ import annotations

from backend.agents.coordinator_agent import (
    run_coordinator_cycle,
    sort_orders_by_priority,
    verify_reason_numbers,
)
from backend.agents.hazard_agent import (
    assess_weather_status,
    mark_weather_unavailable,
    trigger_bridge_collapse,
    trigger_flood_hazard,
)
from backend.agents.intake_agent import process_sos_message
from backend.models import MedicalUrgency, OrderStatus, VehicleStatus
from backend.services.weather import build_weather_status


def test_intake_english_sos_extracts_people_items_and_urgency(fresh_world):
    res = process_sos_message("Indiranagar 60 people trapped, urgent water and food")
    assert res["created"]
    assert res["people"] == 60
    assert res["items"]["water"] > 0 and res["items"]["food"] > 0
    assert res["items"]["medicine"] == 0 and res["items"]["blankets"] == 0
    assert res["medical_urgency"] == "high"
    assert fresh_world.orders[res["order_id"]].raw_sos.startswith("Indiranagar")


def test_intake_kannada_sos_is_critical_with_medicine(fresh_world):
    res = process_sos_message("ಬೆಳ್ಳಂದೂರು ಕ್ಯಾಂಪ್ ನಲ್ಲಿ 95 ಜನ ಸಿಲುಕಿದ್ದಾರೆ, ತುರ್ತು ಔಷಧಿ ಮತ್ತು ನೀರು ಬೇಕು")
    assert res["created"] and res["people"] == 95
    assert res["items"]["medicine"] > 0 and res["items"]["water"] > 0
    assert res["medical_urgency"] == "critical"


def test_intake_hindi_sos(fresh_world):
    res = process_sos_message("कोरमंगला में बाढ़ से 70 लोग फंसे हैं, गंभीर चोटें हैं, तुरंत दवा और खाना चाहिए")
    assert res["created"] and res["people"] == 70
    assert res["items"]["food"] > 0 and res["items"]["medicine"] > 0
    assert res["medical_urgency"] == "critical"


def test_intake_rejects_empty_message(fresh_world):
    assert process_sos_message("   ") == {"created": False, "error": "Empty SOS message"}


def test_priority_order_is_urgency_then_people(fresh_world):
    fresh_world.seed_camp_orders()
    ranked = sort_orders_by_priority(list(fresh_world.orders.values()))
    assert ranked[0].medical_urgency == MedicalUrgency.CRITICAL
    weights = {"critical": 0, "high": 1, "medium": 2, "low": 3}
    keys = [weights[o.medical_urgency.value] for o in ranked]
    assert keys == sorted(keys)


def test_coordinator_cycle_dispatches_every_truck(fresh_world):
    fresh_world.seed_camp_orders()
    results = run_coordinator_cycle()
    assert results, "expected at least one dispatch"
    busy = [v for v in fresh_world.vehicles.values() if v.status == VehicleStatus.EN_ROUTE]
    assert len(busy) == len(fresh_world.vehicles)
    in_transit = [o for o in fresh_world.orders.values() if o.status == OrderStatus.IN_TRANSIT]
    assert in_transit and all(o.coordinator_reason and o.agent_trace for o in in_transit)


def test_trucks_deliver_over_time(fresh_world):
    fresh_world.seed_camp_orders()
    run_coordinator_cycle()
    delivered_total = 0
    for _ in range(4000):
        _changed, completed = fresh_world.tick_vehicles(0.25)
        delivered_total += completed
        if delivered_total:
            break
    assert delivered_total >= 1
    assert fresh_world.snapshot()["impact"]["people_served"] > 0


def test_flood_blocks_roads_and_reroutes(fresh_world):
    fresh_world.seed_camp_orders()
    run_coordinator_cycle()
    result = trigger_flood_hazard()
    assert fresh_world.hazards
    assert any(e.blocked for e in fresh_world.edges.values())
    assert isinstance(result, dict)


def test_bridge_collapse_blocks_an_edge(fresh_world):
    fresh_world.seed_camp_orders()
    run_coordinator_cycle()
    trigger_bridge_collapse()
    assert any(e.blocked for e in fresh_world.edges.values())


def test_severe_weather_creates_hazard_calm_weather_does_not(fresh_world):
    calm = build_weather_status(26.0, 0.0, 0.0, 8.0, 1)
    assess_weather_status(calm, "test")
    assert not fresh_world.hazards
    storm = build_weather_status(22.0, 30.0, 25.0, 50.0, 95)
    assess_weather_status(storm, "test")
    assert fresh_world.hazards
    assert fresh_world.weather.rain_mm == 25.0


def test_weather_unavailable_keeps_app_running(fresh_world):
    status = mark_weather_unavailable()
    assert status.unavailable or status.fetched_at is None


def test_reason_number_verification_rejects_invented_numbers(fresh_world):
    fresh_world.seed_camp_orders()
    order = next(iter(fresh_world.orders.values()))
    veh = next(iter(fresh_world.vehicles.values()))
    args = (order, "Peenya Logistics Hub", veh, 12.3, 4)
    assert verify_reason_numbers(f"Serving {order.people} people over 12.3 km.", *args) is True
    assert verify_reason_numbers("Serving 987654 people.", *args) is False
    assert verify_reason_numbers("", *args) is False
