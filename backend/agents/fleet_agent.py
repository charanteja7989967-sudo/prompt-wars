from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.agents.base import run_gemini_tool_agent
from backend.models import ReliefOrder, VehicleStatus, Warehouse
from backend.services.routing import dijkstra_shortest_path
from backend.world.state import world

SYSTEM_PROMPT = (
    "You are the Fleet Agent for ReliefSwarm Bengaluru. "
    "Use your tools to list idle vehicles whose capacity meets or exceeds the order size, "
    "and pick the closest reachable vehicle to the pickup warehouse (preferring tightest sufficient capacity)."
)


def list_capable_idle_vehicles(
    min_capacity: int,
    warehouse_node: str,
) -> List[Dict[str, Any]]:
    """List idle vehicles with capacity >= min_capacity and safe road distance to warehouse_node."""
    results: List[Dict[str, Any]] = []
    with world._lock:
        for veh in world.vehicles.values():
            if veh.status != VehicleStatus.IDLE or veh.capacity < min_capacity:
                continue
            path_info = dijkstra_shortest_path(
                world.nodes, world.edges, veh.current_node, warehouse_node
            )
            results.append(
                {
                    "vehicle_id": veh.id,
                    "name": veh.name,
                    "capacity": veh.capacity,
                    "current_node": veh.current_node,
                    "distance_to_warehouse_km": path_info[1] if path_info else None,
                    "reachable": path_info is not None,
                }
            )
    results.sort(
        key=lambda v: (
            not v["reachable"],
            v["distance_to_warehouse_km"] if v["distance_to_warehouse_km"] is not None else 9999.0,
            v["capacity"],
        )
    )
    return results


def assign_vehicle_to_order(vehicle_id: str, order_id: str) -> Dict[str, Any]:
    """Assign an idle vehicle to a relief order."""
    with world._lock:
        veh = world.vehicles.get(vehicle_id)
        order = world.orders.get(order_id)
        if not veh or not order:
            return {"assigned": False, "error": "Invalid vehicle_id or order_id"}
        if veh.status != VehicleStatus.IDLE:
            return {"assigned": False, "error": f"Vehicle {veh.id} is {veh.status.value}"}
        if veh.capacity < order.items.total_units():
            return {"assigned": False, "error": "Insufficient vehicle capacity"}
        order.assigned_vehicle_id = veh.id
        veh.assigned_order_id = order.id
        world.state_version += 1
        return {
            "assigned": True,
            "vehicle_id": veh.id,
            "vehicle_name": veh.name,
            "capacity": veh.capacity,
        }


def run_fleet_agent(order: ReliefOrder, warehouse: Warehouse, use_llm: bool = False) -> Optional[str]:
    """Pick an idle vehicle with sufficient capacity and assign it to `order`."""
    needed_units = order.items.total_units()
    candidates = list_capable_idle_vehicles(needed_units, warehouse.node_id)
    reachable = [c for c in candidates if c["reachable"]]

    if not reachable:
        world.add_event(
            agent="FleetAgent",
            action="no_vehicle_available",
            detail=(
                f"No idle vehicle with capacity >= {needed_units} units can reach "
                f"{warehouse.name} for {order.location_name}."
            ),
            level="warning",
            order_id=order.id,
        )
        return None

    text = ""
    used_gemini = False
    if use_llm:
        user_prompt = (
            f"Order {order.id} requires {needed_units} units picked up at {warehouse.name} "
            f"(node {warehouse.node_id}). Call list_capable_idle_vehicles, choose the best "
            f"reachable vehicle, and call assign_vehicle_to_order."
        )
        text, _calls, used_gemini = run_gemini_tool_agent(
            agent_name="FleetAgent",
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            tools=[list_capable_idle_vehicles, assign_vehicle_to_order],
            timeout_sec=5.0,
        )

    with world._lock:
        chosen_vid = order.assigned_vehicle_id

    if not chosen_vid:
        best = reachable[0]
        res = assign_vehicle_to_order(best["vehicle_id"], order.id)
        if not res.get("assigned"):
            return None
        chosen_vid = best["vehicle_id"]

    veh = world.vehicles[chosen_vid]
    note = text or f"Assigned {veh.name} (cap {veh.capacity} >= {needed_units} units) from {veh.current_node}."
    order.agent_trace.append(f"FleetAgent: {note}")
    world.add_event(
        agent="FleetAgent",
        action="vehicle_assigned",
        detail=f"Assigned {veh.name} (capacity {veh.capacity}) for {order.location_name}.",
        level="info",
        used_gemini=used_gemini,
        order_id=order.id,
    )
    return chosen_vid
