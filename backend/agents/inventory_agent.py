from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.agents.base import run_gemini_tool_agent
from backend.models import ItemBundle, ReliefOrder
from backend.services.inventory import find_eligible_warehouses, reserve_stock
from backend.services.routing import dijkstra_shortest_path
from backend.world.state import world

SYSTEM_PROMPT = (
    "You are the Inventory Agent for ReliefSwarm Bengaluru. "
    "Use your tools to inspect which warehouses have enough unreserved stock "
    "for the relief order, select the closest eligible warehouse, and reserve the stock. "
    "All stock math is executed deterministically by tools; never invent quantities."
)


def list_eligible_warehouses(
    water: int,
    food: int,
    medicine: int,
    blankets: int,
    target_node: str,
) -> List[Dict[str, Any]]:
    """Find warehouses with enough unreserved stock and compute safe road distance to target_node."""
    bundle = ItemBundle(water=water, food=food, medicine=medicine, blankets=blankets)
    with world._lock:
        eligible = find_eligible_warehouses(world.warehouses, bundle)
        for item in eligible:
            path_info = dijkstra_shortest_path(
                world.nodes, world.edges, item["node_id"], target_node
            )
            item["distance_to_camp_km"] = path_info[1] if path_info else None
            item["reachable"] = path_info is not None
        eligible.sort(
            key=lambda x: (
                not x["reachable"],
                x["distance_to_camp_km"] if x["distance_to_camp_km"] is not None else 9999.0,
            )
        )
        return eligible


def reserve_warehouse_for_order(warehouse_id: str, order_id: str) -> Dict[str, Any]:
    """Deterministically reserve stock in the selected warehouse for the given order."""
    with world._lock:
        wh = world.warehouses.get(warehouse_id)
        order = world.orders.get(order_id)
        if not wh or not order:
            return {"reserved": False, "error": "Invalid warehouse_id or order_id"}
        ok = reserve_stock(wh, order.items)
        if ok:
            order.assigned_warehouse_id = wh.id
            world.state_version += 1
        return {
            "reserved": ok,
            "warehouse_id": wh.id,
            "warehouse_name": wh.name,
            "order_id": order.id,
        }


def run_inventory_agent(order: ReliefOrder, use_llm: bool = False) -> Optional[str]:
    """Select an eligible warehouse and reserve stock for `order`."""
    candidates = list_eligible_warehouses(
        water=order.items.water,
        food=order.items.food,
        medicine=order.items.medicine,
        blankets=order.items.blankets,
        target_node=order.target_node,
    )
    reachable_candidates = [c for c in candidates if c["reachable"]]
    if not reachable_candidates:
        world.add_event(
            agent="InventoryAgent",
            action="stock_unavailable",
            detail=(
                f"No reachable warehouse has sufficient stock for {order.location_name} "
                f"({order.items.total_units()} units)."
            ),
            level="warning",
            order_id=order.id,
        )
        return None

    text = ""
    used_gemini = False
    if use_llm:
        user_prompt = (
            f"Order {order.id} for {order.location_name} (node {order.target_node}) needs "
            f"water={order.items.water}, food={order.items.food}, medicine={order.items.medicine}, "
            f"blankets={order.items.blankets}. Call list_eligible_warehouses, pick the best reachable "
            f"warehouse, and call reserve_warehouse_for_order."
        )
        text, _calls, used_gemini = run_gemini_tool_agent(
            agent_name="InventoryAgent",
            system_prompt=SYSTEM_PROMPT,
            user_prompt=user_prompt,
            tools=[list_eligible_warehouses, reserve_warehouse_for_order],
            timeout_sec=5.0,
        )

    with world._lock:
        chosen_wh_id = order.assigned_warehouse_id

    if not chosen_wh_id:
        best = reachable_candidates[0]
        res = reserve_warehouse_for_order(best["warehouse_id"], order.id)
        if not res.get("reserved"):
            return None
        chosen_wh_id = best["warehouse_id"]

    wh_name = world.warehouses[chosen_wh_id].name
    note = text or f"Selected {wh_name} (nearest stocked depot) and reserved {order.items.total_units()} units."
    order.agent_trace.append(f"InventoryAgent: {note}")
    world.add_event(
        agent="InventoryAgent",
        action="stock_reserved",
        detail=f"Reserved {order.items.total_units()} units at {wh_name} for {order.location_name}.",
        level="info",
        used_gemini=used_gemini,
        order_id=order.id,
    )
    return chosen_wh_id
