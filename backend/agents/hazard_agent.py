from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from backend.agents.base import run_gemini_tool_agent
from backend.agents.coordinator_agent import replan_affected_deliveries
from backend.models import HazardZone, RoadEdge, WeatherStatus
from backend.services.routing import edge_intersects_hazard
from backend.services.weather import fetch_bengaluru_weather
from backend.world.state import world

SYSTEM_PROMPT = (
    "You are the Hazard Agent for ReliefSwarm Bengaluru. "
    "Monitor live weather and disaster reports, create hazard zones, "
    "and deterministically block all road edges intersecting those zones."
)


def create_hazard_and_block_roads(
    hazard_type: str,
    name: str,
    lat: float,
    lng: float,
    radius_m: float,
    description: str,
    explicit_edge_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a hazard zone in the world state and block affected road edges."""
    blocked_ids: List[str] = []
    blocked_names: List[str] = []

    with world._lock:
        hazard = HazardZone(
            id=f"haz-{uuid.uuid4().hex[:6]}",
            type=hazard_type,
            name=name,
            lat=lat,
            lng=lng,
            radius_m=radius_m,
            description=description,
        )

        if explicit_edge_id and explicit_edge_id in world.edges:
            edge = world.edges[explicit_edge_id]
            edge.blocked = True
            edge.blocked_reason = name
            blocked_ids.append(edge.id)
            blocked_names.append(edge.name)
        else:
            for edge in world.edges.values():
                if edge_intersects_hazard(edge, world.nodes, hazard):
                    edge.blocked = True
                    edge.blocked_reason = name
                    blocked_ids.append(edge.id)
                    blocked_names.append(edge.name)

        hazard.blocked_edges = blocked_ids
        world.hazards[hazard.id] = hazard
        world.state_version += 1

    world.add_event(
        agent="HazardAgent",
        action=f"{hazard_type}_detected",
        detail=(
            f"{name}: {description}. Blocked {len(blocked_ids)} road segment(s): "
            f"{', '.join(blocked_names) if blocked_names else 'none'}."
        ),
        level="danger",
    )

    rerouted = replan_affected_deliveries(blocked_ids, name)
    return {
        "hazard_id": hazard.id,
        "name": name,
        "blocked_edges": blocked_ids,
        "blocked_road_names": blocked_names,
        "rerouted_orders": rerouted,
    }


def _find_active_route_edge(prefer_bridge: bool = False) -> Optional[RoadEdge]:
    """Find an unblocked road edge that an active EN_ROUTE truck is currently using or about to traverse."""
    from backend.services.routing import find_edge_between

    candidates: List[RoadEdge] = []
    for veh in world.vehicles.values():
        if veh.status.value != "en_route" or len(veh.route_nodes) < 2:
            continue
        # Look ahead first (segment_index + 1 onward), then current segment
        indices = list(range(veh.route_segment_index + 1, len(veh.route_nodes) - 1)) + [
            veh.route_segment_index
        ]
        for i in indices:
            if i < 0 or i >= len(veh.route_nodes) - 1:
                continue
            u, v = veh.route_nodes[i], veh.route_nodes[i + 1]
            if u == "__current__" or v == "__current__":
                continue
            edge = find_edge_between(world.edges, u, v)
            if edge and not edge.blocked:
                if prefer_bridge and edge.is_bridge:
                    return edge
                candidates.append(edge)
    return candidates[0] if candidates else None


def trigger_flood_hazard(
    area: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    radius_m: float = 2000.0,
) -> Dict[str, Any]:
    """Trigger a flood zone on an active delivery corridor (or Bellandur) and force <5s reroute."""
    target_lat, target_lng, target_label = lat, lng, area or "Bellandur-ORR Flood Zone"

    if target_lat is None or target_lng is None:
        with world._lock:
            chosen_edge = _find_active_route_edge(prefer_bridge=False)
            if chosen_edge:
                na = world.nodes[chosen_edge.from_node]
                nb = world.nodes[chosen_edge.to_node]
                target_lat = round((na.lat + nb.lat) / 2.0, 5)
                target_lng = round((na.lng + nb.lng) / 2.0, 5)
                target_label = f"Flash Flood at {chosen_edge.name}"
                radius_m = 1800.0
            else:
                target_lat, target_lng = 12.9279, 77.6762
                target_label = "Bellandur Lake Flash Flood"

    return create_hazard_and_block_roads(
        hazard_type="flood",
        name=target_label,
        lat=target_lat,
        lng=target_lng,
        radius_m=radius_m,
        description="Severe waterlogging submerging carriageway; corridor closed",
    )


def trigger_bridge_collapse(edge_id: Optional[str] = None) -> Dict[str, Any]:
    """Collapse a bridge/road segment that an active truck is using right now and force <5s reroute."""
    chosen: Optional[RoadEdge] = None
    with world._lock:
        if edge_id and edge_id in world.edges:
            chosen = world.edges[edge_id]
        else:
            chosen = _find_active_route_edge(prefer_bridge=True)
            if not chosen:
                for e in world.edges.values():
                    if not e.blocked and e.is_bridge:
                        chosen = e
                        break

        if not chosen:
            return {"error": "No open bridge edges left to collapse"}

        na = world.nodes[chosen.from_node]
        nb = world.nodes[chosen.to_node]
        mid_lat = round((na.lat + nb.lat) / 2.0, 5)
        mid_lng = round((na.lng + nb.lng) / 2.0, 5)
        edge_name = chosen.name
        chosen_id = chosen.id

    return create_hazard_and_block_roads(
        hazard_type="bridge_collapse",
        name=f"Collapsed: {edge_name}",
        lat=mid_lat,
        lng=mid_lng,
        radius_m=900.0,
        description=f"Structural failure reported on {edge_name}; span impassable",
        explicit_edge_id=chosen_id,
    )


def assess_weather_status(weather: WeatherStatus, source: str = "Open-Meteo") -> Dict[str, Any]:
    """Update world weather and raise a flood hazard zone if live weather exceeds severe thresholds."""
    with world._lock:
        world.weather = weather
        world.state_version += 1

    rain = weather.rain_mm or 0.0
    wind = weather.wind_speed_kmh or 0.0
    code = weather.weather_code or 0

    def create_weather_flood_zone(area_name: str, lat: float, lng: float, radius_m: float) -> Dict[str, Any]:
        return create_hazard_and_block_roads(
            hazard_type="weather",
            name=area_name,
            lat=lat,
            lng=lng,
            radius_m=radius_m,
            description=f"Live {source} trigger ({weather.summary})",
        )

    severe = rain >= 5.0 or wind >= 35.0 or code in {65, 81, 82, 95, 96, 99}
    hazard_created = None

    if severe:
        user_prompt = (
            f"Live Bengaluru weather from {source}: {weather.summary}. "
            f"Heavy weather threshold exceeded. Call create_weather_flood_zone at a low-lying Bengaluru "
            f"corridor (e.g. Bellandur 12.9279, 77.6762 with radius 1800m)."
        )
        _text, calls, _used_gemini = run_gemini_tool_agent(
            agent_name="HazardAgent",
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            tools=[create_weather_flood_zone],
            max_turns=2,
            timeout_sec=5.0,
        )
        if calls:
            hazard_created = calls[0]["result"]
        else:
            hazard_created = create_weather_flood_zone("Weather Flood Alert: Bellandur", 12.9279, 77.6762, 1800.0)
    else:
        world.add_event(
            agent="HazardAgent",
            action="weather_checked",
            detail=f"{source} Bengaluru: {weather.summary}. No new weather road closures required.",
            level="info",
        )

    return {"weather": weather.model_dump(), "severe": severe, "hazard": hazard_created}


def mark_weather_unavailable() -> WeatherStatus:
    """Keep last known weather if present, otherwise mark weather unavailable without failing."""
    with world._lock:
        world.weather.unavailable = True
        if not world.weather.fetched_at:
            world.weather.summary = "Weather unavailable"
        world.state_version += 1
        return world.weather


async def check_live_weather_and_assess() -> Dict[str, Any]:
    """Fetch Open-Meteo weather from backend as backup and let Hazard Agent assess it."""
    weather: WeatherStatus = await fetch_bengaluru_weather()
    return assess_weather_status(weather, source="Open-Meteo")
