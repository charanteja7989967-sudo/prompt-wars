from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from backend.agents.base import run_gemini_tool_agent
from backend.models import ReliefOrder, Vehicle
from backend.services.routing import dijkstra_shortest_path
from backend.world.state import world

SYSTEM_PROMPT = (
    "You are the Route Agent for ReliefSwarm Bengaluru. "
    "Use compute_safe_delivery_route to run deterministic Dijkstra shortest safe path "
    "from the vehicle's current node via the pickup warehouse to the relief camp, "
    "skipping all blocked road edges."
)


def compute_safe_delivery_route(
    vehicle_node: str,
    warehouse_node: str,
    camp_node: str,
) -> Dict[str, Any]:
    """Compute deterministic Dijkstra shortest safe path: vehicle -> warehouse -> camp."""
    with world._lock:
        leg1 = dijkstra_shortest_path(world.nodes, world.edges, vehicle_node, warehouse_node)
        if leg1 is None:
            return {"reachable": False, "error": f"No safe path from {vehicle_node} to {warehouse_node}"}
        leg2 = dijkstra_shortest_path(world.nodes, world.edges, warehouse_node, camp_node)
        if leg2 is None:
            return {"reachable": False, "error": f"No safe path from {warehouse_node} to {camp_node}"}

        path1, dist1 = leg1
        path2, dist2 = leg2
        full_path = path1 + path2[1:]
        total_km = round(dist1 + dist2, 2)
        return {
            "reachable": True,
            "route_nodes": full_path,
            "total_distance_km": total_km,
            "hop_count": max(0, len(full_path) - 1),
        }


def compute_reroute_path(start_node: str, target_node: str) -> Optional[Tuple[List[str], float]]:
    """Deterministic sub-millisecond Dijkstra reroute from start_node to target_node."""
    with world._lock:
        return dijkstra_shortest_path(world.nodes, world.edges, start_node, target_node)


def run_route_agent(
    order: ReliefOrder,
    vehicle: Vehicle,
    warehouse_node: str,
    use_llm: bool = False,
) -> Optional[Tuple[List[str], float]]:
    """Plan a safe shortest path for `vehicle` to fulfill `order` via `warehouse_node`."""
    route_info = compute_safe_delivery_route(
        vehicle.current_node, warehouse_node, order.target_node
    )
    if not route_info.get("reachable"):
        world.add_event(
            agent="RouteAgent",
            action="route_blocked",
            detail=f"No safe Dijkstra path for {vehicle.name} to {order.location_name}: {route_info.get('error')}.",
            level="danger",
            order_id=order.id,
        )
        return None

    text = ""
    used_gemini = False
    if use_llm:
        user_prompt = (
            f"Compute the safe delivery route for vehicle {vehicle.name} at {vehicle.current_node}, "
            f"picking up at {warehouse_node} and delivering to {order.location_name} ({order.target_node}). "
            f"Call compute_safe_delivery_route and summarize the path in one short sentence."
        )
        text, _calls, used_gemini = run_gemini_tool_agent(
            agent_name="RouteAgent",
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            tools=[compute_safe_delivery_route],
            max_turns=2,
            timeout_sec=4.0,
        )

    path: List[str] = route_info["route_nodes"]
    total_km: float = route_info["total_distance_km"]
    summary = text or f"Dijkstra safe path ({len(path) - 1} hops, {total_km} km): {' -> '.join(path)}."
    order.agent_trace.append(f"RouteAgent: {summary}")
    world.add_event(
        agent="RouteAgent",
        action="route_planned",
        detail=f"Safe path for {vehicle.name} -> {order.location_name}: {total_km} km ({len(path) - 1} segments).",
        level="info",
        used_gemini=used_gemini,
        order_id=order.id,
    )
    return path, total_km
