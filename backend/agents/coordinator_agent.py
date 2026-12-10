from __future__ import annotations

import json
import uuid
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.agents.base import run_gemini_json_call
from backend.agents.fleet_agent import run_fleet_agent
from backend.agents.inventory_agent import run_inventory_agent
from backend.agents.route_agent import (
    compute_reroute_path,
    compute_safe_delivery_route,
    run_route_agent,
)
from backend.models import (
    ItemBundle,
    MedicalUrgency,
    OrderStatus,
    ReliefOrder,
    Vehicle,
    VehicleStatus,
)
from backend.services.inventory import (
    can_fulfill,
    find_eligible_warehouses,
    release_stock,
    reserve_stock,
)
from backend.services.routing import (
    dijkstra_shortest_path,
    find_edge_between,
    haversine_km,
    nearest_node,
    route_coordinates,
)
from backend.world.state import world

SYSTEM_PROMPT = (
    "You are the Coordinator Agent for ReliefSwarm Bengaluru. "
    "Given pending relief orders and their precomputed feasible warehouse/vehicle/route options, "
    "rank ALL orders strictly by: (1) medical urgency (critical > high > medium > low), "
    "(2) people count (highest first), (3) wait_rank (lowest/oldest first). "
    "Return a JSON array of objects: "
    "[{\"order_id\": \"...\", \"priority_rank\": 1, \"reason\": \"...\"}]. "
    "Each reason must be one crisp sentence mentioning people, medical urgency, vehicle_name, "
    "vehicle_capacity, warehouse_name, and distance_km using ONLY the exact numbers given (no timestamps)."
)

URGENCY_RANK = {
    MedicalUrgency.CRITICAL: 0,
    MedicalUrgency.HIGH: 1,
    MedicalUrgency.MEDIUM: 2,
    MedicalUrgency.LOW: 3,
}


def sort_orders_by_priority(orders: List[ReliefOrder]) -> List[ReliefOrder]:
    """Deterministic priority ordering: medical urgency > people count > wait time."""
    return sorted(
        orders,
        key=lambda o: (
            URGENCY_RANK.get(o.medical_urgency, 99),
            -o.people,
            o.created_at,
        ),
    )


def get_prioritized_pending_orders() -> List[Dict[str, Any]]:
    """Return approved pending relief orders sorted by medical urgency > people > wait time."""
    with world._lock:
        pending = [
            o
            for o in world.orders.values()
            if o.status in (OrderStatus.PENDING, OrderStatus.BLOCKED)
            and o.approval_status == "approved"
        ]
        ordered = sort_orders_by_priority(pending)
        return [
            {
                "order_id": o.id,
                "location_name": o.location_name,
                "target_node": o.target_node,
                "medical_urgency": o.medical_urgency.value,
                "people": o.people,
                "total_units": o.items.total_units(),
                "items": o.items.to_dict(),
                "created_at": o.created_at,
                "status": o.status.value,
            }
            for o in ordered
        ]


def _rollback_partial_assignment(order: ReliefOrder, reason: str = "") -> None:
    released_wh_name = None
    with world._lock:
        if order.assigned_warehouse_id and order.assigned_warehouse_id in world.warehouses:
            wh = world.warehouses[order.assigned_warehouse_id]
            release_stock(wh, order.items)
            released_wh_name = wh.name
        if order.assigned_vehicle_id and order.assigned_vehicle_id in world.vehicles:
            veh = world.vehicles[order.assigned_vehicle_id]
            if veh.assigned_order_id == order.id:
                veh.assigned_order_id = None
                veh.status = VehicleStatus.IDLE
                veh.pickup_node = None
                veh.phase = ""
        order.assigned_warehouse_id = None
        order.assigned_vehicle_id = None
        world.state_version += 1

    if released_wh_name:
        world.add_event(
            agent="InventoryAgent",
            action="reservation_released",
            detail=(
                f"Released {order.items.total_units()} reserved units at {released_wh_name} "
                f"for {order.location_name}{f' ({reason})' if reason else ''}."
            ),
            level="info",
            order_id=order.id,
        )


def _split_bundle_for_capacity(items: ItemBundle, max_units: int) -> Tuple[ItemBundle, ItemBundle]:
    """Deterministically split an ItemBundle so load <= max_units, prioritizing medicine > water > food > blankets."""
    remaining_cap = max(0, max_units)
    load_vals = {"medicine": 0, "water": 0, "food": 0, "blankets": 0}
    rem_vals = items.to_dict()

    for key in ("medicine", "water", "food", "blankets"):
        take = min(rem_vals[key], remaining_cap)
        load_vals[key] = take
        rem_vals[key] -= take
        remaining_cap -= take

    return ItemBundle(**load_vals), ItemBundle(**rem_vals)


def _allowed_numbers_for_assignment(
    order: ReliefOrder,
    warehouse_name: str,
    vehicle: Vehicle,
    total_km: float,
    hops: int,
) -> Set[float]:
    allowed: Set[float] = {
        float(order.people),
        float(order.items.water),
        float(order.items.food),
        float(order.items.medicine),
        float(order.items.blankets),
        float(order.items.total_units()),
        float(vehicle.capacity),
        round(total_km, 2),
        round(total_km, 1),
        float(round(total_km)),
        float(hops),
        float(order.reroute_count),
    }
    for text_field in (vehicle.name, warehouse_name, order.location_name):
        for num_str in re.findall(r"\b\d+(?:\.\d+)?\b", text_field):
            allowed.add(float(num_str))
    return allowed


def verify_reason_numbers(
    reason: str,
    order: ReliefOrder,
    warehouse_name: str,
    vehicle: Vehicle,
    total_km: float,
    hops: int,
) -> bool:
    """Return True iff every number appearing in Gemini's reason matches real world/assignment facts."""
    if not reason or not reason.strip():
        return False
    allowed = _allowed_numbers_for_assignment(order, warehouse_name, vehicle, total_km, hops)
    found = re.findall(r"\b\d+(?:\.\d+)?\b", reason)
    for num_str in found:
        val = float(num_str)
        if not any(abs(val - a) <= 0.06 for a in allowed):
            return False
    return True


def _deterministic_reason(
    order: ReliefOrder,
    warehouse_name: str,
    vehicle: Vehicle,
    total_km: float,
) -> str:
    return (
        f"Prioritized {order.medical_urgency.value.upper()} urgency ({order.people} people, "
        f"{order.items.total_units()} units); assigned {vehicle.name} (capacity {vehicle.capacity}) "
        f"from {warehouse_name} along {total_km} km safe Dijkstra route."
    )


def _max_reachable_idle_capacity() -> int:
    with world._lock:
        caps = [v.capacity for v in world.vehicles.values() if v.status == VehicleStatus.IDLE]
        return max(caps) if caps else 0


def propose_plan_for_order(order_id: str) -> Dict[str, Any]:
    """Compute the best (warehouse, idle vehicle, safe distance_km) proposal excluding rejected_plans."""
    with world._lock:
        order = world.orders.get(order_id)
        if not order or order.status not in (OrderStatus.PENDING, OrderStatus.BLOCKED):
            return {"proposed": False}

        idle_vehs = [v for v in world.vehicles.values() if v.status == VehicleStatus.IDLE]
        if not idle_vehs:
            order.proposed_warehouse_id = None
            order.proposed_vehicle_id = None
            order.proposed_distance_km = None
            return {"proposed": False, "reason": "No idle vehicles"}

        max_cap = max(v.capacity for v in idle_vehs)
        load_bundle = order.items
        if load_bundle.total_units() > max_cap and max_cap >= 25:
            load_bundle, _ = _split_bundle_for_capacity(order.items, max_cap)
        need_units = load_bundle.total_units()

        candidates: List[Tuple[float, int, str, str]] = []
        for wh in world.warehouses.values():
            if not can_fulfill(wh, load_bundle):
                continue
            for veh in idle_vehs:
                if veh.capacity < need_units:
                    continue
                route_info = compute_safe_delivery_route(veh.current_node, wh.node_id, order.target_node)
                if not route_info.get("reachable"):
                    continue
                candidates.append((float(route_info["total_distance_km"]), veh.capacity, wh.id, veh.id))

        candidates.sort(key=lambda x: (x[0], x[1]))
        rejected_set = set(order.rejected_plans)
        filtered = [c for c in candidates if f"{c[2]}|{c[3]}" not in rejected_set]

        if not filtered and candidates:
            # All current combinations were rejected once; keep only the most recent rejection if multiple exist
            last_rejected = order.rejected_plans[-1] if order.rejected_plans else None
            order.rejected_plans = [last_rejected] if (last_rejected and len(candidates) > 1) else []
            filtered = [c for c in candidates if f"{c[2]}|{c[3]}" not in set(order.rejected_plans)]

        if not filtered:
            order.proposed_warehouse_id = None
            order.proposed_vehicle_id = None
            order.proposed_distance_km = None
            return {"proposed": False}

        dist_km, _cap, wh_id, veh_id = filtered[0]
        order.proposed_warehouse_id = wh_id
        order.proposed_vehicle_id = veh_id
        order.proposed_distance_km = dist_km
        world.state_version += 1
        return {
            "proposed": True,
            "warehouse_id": wh_id,
            "vehicle_id": veh_id,
            "distance_km": dist_km,
        }


def propose_plans_for_pending_orders() -> None:
    """Refresh proposed truck, warehouse, and distance for all orders awaiting approval."""
    with world._lock:
        pending_ids = [
            o.id
            for o in sort_orders_by_priority(list(world.orders.values()))
            if o.status == OrderStatus.PENDING and o.approval_status == "pending_approval"
        ]
    for oid in pending_ids:
        propose_plan_for_order(oid)


def reject_and_repropose_order(order_id: str) -> Optional[Dict[str, Any]]:
    """Keep the order pending in Approve mode, blacklist current proposal, and propose the next-best plan."""
    with world._lock:
        order = world.orders.get(order_id)
        if not order or order.status in (OrderStatus.DELIVERED, OrderStatus.IN_TRANSIT):
            return None
        old_wh = order.proposed_warehouse_id
        old_veh = order.proposed_vehicle_id
        if old_wh and old_veh:
            pair_key = f"{old_wh}|{old_veh}"
            if pair_key not in order.rejected_plans:
                order.rejected_plans.append(pair_key)
        order.status = OrderStatus.PENDING
        order.approval_status = "pending_approval"

    next_plan = propose_plan_for_order(order_id)
    with world._lock:
        order = world.orders[order_id]
        old_veh_name = world.vehicles[old_veh].name if old_veh and old_veh in world.vehicles else "previous plan"
        if next_plan.get("proposed"):
            new_wh = world.warehouses[next_plan["warehouse_id"]].name
            new_veh = world.vehicles[next_plan["vehicle_id"]].name
            detail = (
                f"Rejected {old_veh_name} for {order.location_name}; kept order pending and proposed "
                f"next-best: {new_veh} from {new_wh} ({next_plan['distance_km']} km)."
            )
        else:
            detail = f"Rejected {old_veh_name} for {order.location_name}; order kept pending (no alternate idle vehicle available)."
        world.state_version += 1

    world.add_event(
        agent="CoordinatorAgent",
        action="plan_rejected_next_proposed",
        detail=detail,
        level="warning",
        order_id=order_id,
    )
    return {"order_id": order_id, "next_plan": next_plan}


def _preview_cycle_candidates(ordered_pending: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Simulate greedy feasible matches so the single Gemini call sees exact capacities, warehouses, and km."""
    with world._lock:
        sim_idle = [
            {"id": v.id, "name": v.name, "capacity": v.capacity, "node": v.current_node}
            for v in world.vehicles.values()
            if v.status == VehicleStatus.IDLE
        ]
        sim_avail: Dict[str, Dict[str, int]] = {
            wh_id: {
                k: max(0, getattr(wh.stock, k) - getattr(wh.reserved, k))
                for k in ("water", "food", "medicine", "blankets")
            }
            for wh_id, wh in world.warehouses.items()
        }

        previews: List[Dict[str, Any]] = []
        for idx, item in enumerate(ordered_pending, start=1):
            order = world.orders.get(item["order_id"])
            if not order or not sim_idle:
                previews.append({**item, "feasible": False})
                continue

            max_cap = max(v["capacity"] for v in sim_idle)
            load_bundle = order.items
            split_note = ""
            if load_bundle.total_units() > max_cap:
                if max_cap < 25:
                    previews.append({**item, "feasible": False})
                    continue
                load_bundle, rem_bundle = _split_bundle_for_capacity(order.items, max_cap)
                split_note = f"split {load_bundle.total_units()} of {order.items.total_units()} units"

            need_units = load_bundle.total_units()
            # Eligible simulated warehouses sorted by distance to target
            wh_choices = []
            for wh_id, wh in world.warehouses.items():
                avail = sim_avail[wh_id]
                if all(avail[k] >= getattr(load_bundle, k) for k in ("water", "food", "medicine", "blankets")):
                    leg2 = dijkstra_shortest_path(world.nodes, world.edges, wh.node_id, order.target_node)
                    if leg2:
                        wh_choices.append((leg2[1], wh))
            wh_choices.sort(key=lambda x: x[0])

            chosen_match = None
            for dist2, wh in wh_choices:
                veh_choices = []
                for v in sim_idle:
                    if v["capacity"] < need_units:
                        continue
                    leg1 = dijkstra_shortest_path(world.nodes, world.edges, v["node"], wh.node_id)
                    if leg1:
                        veh_choices.append((leg1[1], v["capacity"], v))
                veh_choices.sort(key=lambda x: (x[0], x[1]))
                if veh_choices:
                    dist1, _cap, chosen_v = veh_choices[0]
                    chosen_match = (wh, chosen_v, round(dist1 + dist2, 2))
                    break

            if not chosen_match:
                previews.append({**item, "feasible": False})
                continue

            wh, chosen_v, total_km = chosen_match
            sim_idle.remove(chosen_v)
            for k in ("water", "food", "medicine", "blankets"):
                sim_avail[wh.id][k] -= getattr(load_bundle, k)

            previews.append(
                {
                    "order_id": order.id,
                    "location_name": order.location_name,
                    "medical_urgency": order.medical_urgency.value,
                    "people": order.people,
                    "load_units": need_units,
                    "wait_rank": idx,
                    "feasible": True,
                    "warehouse_name": wh.name,
                    "vehicle_name": chosen_v["name"],
                    "vehicle_capacity": chosen_v["capacity"],
                    "distance_km": total_km,
                    "split_note": split_note,
                }
            )
        return previews


def dispatch_relief_order(
    order_id: str,
    reason: str = "",
    used_gemini: bool = False,
) -> Dict[str, Any]:
    """Orchestrate Inventory, Fleet, and Route agents deterministically for a single approved order."""
    with world._lock:
        order = world.orders.get(order_id)
        if not order:
            return {"dispatched": False, "error": f"Unknown order {order_id}"}
        if order.approval_status != "approved":
            return {"dispatched": False, "error": "Order awaiting operator approval"}
        if order.status not in (OrderStatus.PENDING, OrderStatus.BLOCKED):
            return {"dispatched": False, "error": f"Order {order.status.value}"}
        _rollback_partial_assignment(order)

        max_cap = _max_reachable_idle_capacity()
        if max_cap == 0:
            return {"dispatched": False, "error": "No idle vehicles available"}

        needed_units = order.items.total_units()
        if needed_units > max_cap:
            if max_cap < 25:
                return {
                    "dispatched": False,
                    "error": f"Order needs {needed_units} units; max idle capacity is {max_cap}",
                }
            load_bundle, rem_bundle = _split_bundle_for_capacity(order.items, max_cap)
            if load_bundle.total_units() == 0:
                return {"dispatched": False, "error": "Cannot split bundle for available capacity"}
            base_loc = order.location_name.replace(" (Remaining)", "")
            rem_order = ReliefOrder(
                id=f"ord-{uuid.uuid4().hex[:6]}",
                camp_id=order.camp_id,
                location_name=f"{base_loc} (Remaining)",
                target_node=order.target_node,
                items=rem_bundle,
                people=order.people,
                medical_urgency=order.medical_urgency,
                source=order.source,
                raw_sos=order.raw_sos,
                created_at=order.created_at,
                status=OrderStatus.PENDING,
                approval_status=order.approval_status,
            )
            order.items = load_bundle
            world.orders[rem_order.id] = rem_order
            world.state_version += 1
            world.add_event(
                agent="CoordinatorAgent",
                action="order_split",
                detail=(
                    f"Order for {base_loc} ({needed_units} units) exceeds max idle capacity ({max_cap}); "
                    f"sending {load_bundle.total_units()} units now and keeping {rem_bundle.total_units()} units pending."
                ),
                level="info",
                order_id=order.id,
            )

    wh_id = None
    veh_id = None
    # Honor the operator-approved proposed plan if it is still feasible and idle
    with world._lock:
        if order.proposed_warehouse_id and order.proposed_vehicle_id:
            p_wh = world.warehouses.get(order.proposed_warehouse_id)
            p_veh = world.vehicles.get(order.proposed_vehicle_id)
            if (
                p_wh
                and p_veh
                and p_veh.status == VehicleStatus.IDLE
                and p_veh.capacity >= order.items.total_units()
                and can_fulfill(p_wh, order.items)
            ):
                route_chk = compute_safe_delivery_route(p_veh.current_node, p_wh.node_id, order.target_node)
                if route_chk.get("reachable"):
                    reserve_stock(p_wh, order.items)
                    order.assigned_warehouse_id = p_wh.id
                    order.assigned_vehicle_id = p_veh.id
                    p_veh.assigned_order_id = order.id
                    order.agent_trace.append(
                        f"InventoryAgent: Reserved {order.items.total_units()} units at {p_wh.name} (approved plan)."
                    )
                    order.agent_trace.append(
                        f"FleetAgent: Assigned {p_veh.name} (cap {p_veh.capacity}) (approved plan)."
                    )
                    wh_id = p_wh.id
                    veh_id = p_veh.id

    if not wh_id:
        wh_id = run_inventory_agent(order)
        if not wh_id:
            return {"dispatched": False, "error": "No reachable warehouse with sufficient stock"}

    warehouse = world.warehouses[wh_id]
    if not veh_id:
        veh_id = run_fleet_agent(order, warehouse)
        if not veh_id:
            _rollback_partial_assignment(order, reason="no vehicle with sufficient capacity")
            return {"dispatched": False, "error": "No idle vehicle with sufficient capacity"}

    vehicle = world.vehicles[veh_id]
    route_res = run_route_agent(order, vehicle, warehouse.node_id)
    if not route_res:
        _rollback_partial_assignment(order, reason="no safe Dijkstra route")
        return {"dispatched": False, "error": "No safe route available"}

    path, total_km = route_res
    hops = max(0, len(path) - 1)
    code_reason = _deterministic_reason(order, warehouse.name, vehicle, total_km)

    candidate_reason = (reason or "").strip()
    if candidate_reason and verify_reason_numbers(
        candidate_reason, order, warehouse.name, vehicle, total_km, hops
    ):
        final_reason = candidate_reason
        reason_used_gemini = used_gemini
    else:
        final_reason = code_reason
        reason_used_gemini = False

    with world._lock:
        order.coordinator_reason = final_reason
        order.agent_trace.append(f"CoordinatorAgent: {final_reason}")
        world.assign_vehicle_route(
            vehicle.id,
            order.id,
            path,
            total_km,
            pickup_node=warehouse.node_id,
        )

    world.add_event(
        agent="CoordinatorAgent",
        action="order_dispatched",
        detail=f"Dispatched {vehicle.name} -> {order.location_name} ({total_km} km, {vehicle.phase}). Why: {final_reason}",
        level="success",
        used_gemini=reason_used_gemini,
        order_id=order.id,
    )
    return {
        "dispatched": True,
        "order_id": order.id,
        "location_name": order.location_name,
        "medical_urgency": order.medical_urgency.value,
        "people": order.people,
        "total_units": order.items.total_units(),
        "warehouse_id": warehouse.id,
        "warehouse_name": warehouse.name,
        "vehicle_id": vehicle.id,
        "vehicle_name": vehicle.name,
        "vehicle_capacity": vehicle.capacity,
        "distance_km": total_km,
        "phase": vehicle.phase,
        "hops": hops,
        "reason": final_reason,
        "used_gemini": reason_used_gemini,
    }


def preempt_for_critical_orders() -> List[Dict[str, Any]]:
    """
    If a CRITICAL approved order is waiting and no idle truck can serve it,
    reassign the nearest truck still 'Heading to warehouse' on a MEDIUM or LOW order.
    """
    preempted_dispatches: List[Dict[str, Any]] = []
    with world._lock:
        critical_waiting = sort_orders_by_priority(
            [
                o
                for o in world.orders.values()
                if o.status in (OrderStatus.PENDING, OrderStatus.BLOCKED)
                and o.approval_status == "approved"
                and o.medical_urgency == MedicalUrgency.CRITICAL
            ]
        )

    for crit in critical_waiting:
        # Check if any idle truck can already serve this critical order (or partial >=25)
        with world._lock:
            idle_vehs = [v for v in world.vehicles.values() if v.status == VehicleStatus.IDLE]
            if idle_vehs:
                continue

            # All trucks are busy: look for trucks still "Heading to warehouse" on MEDIUM/LOW orders
            candidates: List[Tuple[bool, float, Vehicle, ReliefOrder, str]] = []
            for veh in world.vehicles.values():
                if veh.status != VehicleStatus.EN_ROUTE or veh.phase != "Heading to warehouse":
                    continue
                cur_order = world.orders.get(veh.assigned_order_id or "")
                if not cur_order or cur_order.medical_urgency not in (
                    MedicalUrgency.MEDIUM,
                    MedicalUrgency.LOW,
                ):
                    continue
                anchor = nearest_node(world.nodes, veh.lat, veh.lng)
                # Find closest eligible warehouse for critical order (or split cap if oversized)
                check_bundle = crit.items
                if check_bundle.total_units() > veh.capacity:
                    if veh.capacity < 25:
                        continue
                    check_bundle, _ = _split_bundle_for_capacity(crit.items, veh.capacity)
                for wh in world.warehouses.values():
                    if not can_fulfill(wh, check_bundle):
                        continue
                    rinfo = compute_safe_delivery_route(anchor.id, wh.node_id, crit.target_node)
                    if not rinfo.get("reachable"):
                        continue
                    fits_full = veh.capacity >= crit.items.total_units()
                    candidates.append((not fits_full, float(rinfo["total_distance_km"]), veh, cur_order, anchor.id))

            if not candidates:
                continue

            candidates.sort(key=lambda x: (x[0], x[1]))
            _not_full, _dist, chosen_veh, low_order, anchor_node_id = candidates[0]

            prev_lat, prev_lng = chosen_veh.lat, chosen_veh.lng
            # Release stock reservation & revert the MEDIUM/LOW order back to PENDING
            if low_order.assigned_warehouse_id and low_order.assigned_warehouse_id in world.warehouses:
                release_stock(world.warehouses[low_order.assigned_warehouse_id], low_order.items)
            low_order.status = OrderStatus.PENDING
            low_order.assigned_warehouse_id = None
            low_order.assigned_vehicle_id = None
            low_order.delivery_phase = ""
            low_order.route_nodes = []
            low_order.route_distance_km = 0.0
            low_order.proposed_warehouse_id = None
            low_order.proposed_vehicle_id = None
            low_order.proposed_distance_km = None

            chosen_veh.status = VehicleStatus.IDLE
            chosen_veh.assigned_order_id = None
            chosen_veh.pickup_node = None
            chosen_veh.phase = ""
            chosen_veh.route_nodes = []
            chosen_veh.route_coords = []
            chosen_veh.route_segment_index = 0
            chosen_veh.segment_progress = 0.0
            chosen_veh.current_node = anchor_node_id
            chosen_veh.lat = world.nodes[anchor_node_id].lat
            chosen_veh.lng = world.nodes[anchor_node_id].lng
            world.state_version += 1

        world.add_event(
            agent="CoordinatorAgent",
            action="critical_preemption",
            detail=(
                f"CRITICAL order for {crit.location_name} arrived while all trucks were busy; "
                f"reassigned {chosen_veh.name} (was Heading to warehouse for {low_order.medical_urgency.value.upper()} "
                f"{low_order.location_name})."
            ),
            level="warning",
            order_id=crit.id,
        )

        res = dispatch_relief_order(crit.id, reason="", used_gemini=False)
        if res.get("dispatched"):
            # Smoothly preserve the truck's exact current coordinates if it was mid-segment
            with world._lock:
                v_obj = world.vehicles[chosen_veh.id]
                if haversine_km(prev_lat, prev_lng, v_obj.lat, v_obj.lng) > 0.03:
                    v_obj.lat = prev_lat
                    v_obj.lng = prev_lng
                    v_obj.route_nodes = ["__current__", *v_obj.route_nodes]
                    v_obj.route_coords = [[prev_lat, prev_lng], *v_obj.route_coords]
                    v_obj.route_segment_index = 0
                    v_obj.segment_progress = 0.0
                    world.state_version += 1
            preempted_dispatches.append(res)

    return preempted_dispatches


def run_coordinator_cycle(max_dispatches: int = 8) -> List[Dict[str, Any]]:
    """
    Run ONE Gemini call per dispatch cycle to rank all pending approved orders and write all reasons,
    verify numbers deterministically in code, and dispatch down the priority queue without stopping.
    """
    preempt_results = preempt_for_critical_orders()

    ordered_pending = get_prioritized_pending_orders()
    if not ordered_pending:
        return preempt_results

    idle_count = sum(1 for v in world.vehicles.values() if v.status == VehicleStatus.IDLE)
    if idle_count == 0:
        return preempt_results

    previews = _preview_cycle_candidates(ordered_pending)
    feasible_previews = [p for p in previews if p.get("feasible")]
    if not feasible_previews:
        propose_plans_for_pending_orders()
        return preempt_results

    # ONE Gemini call for the entire cycle: rank all feasible orders and write all Why? reasons
    gemini_reasons: Dict[str, str] = {}
    ranked_ids: List[str] = []
    used_gemini = False

    user_prompt = (
        f"Pending feasible relief orders ({len(feasible_previews)} total, {idle_count} idle trucks):\n"
        f"{json.dumps(feasible_previews, indent=2)}\n\n"
        f"Rank ALL of these orders by medical_urgency (critical > high > medium > low), then people, "
        f"then wait_rank (smaller = older). Return JSON array of objects with order_id, priority_rank (1..N), "
        f"and a crisp one-line reason mentioning vehicle_name, vehicle_capacity, warehouse_name, distance_km, "
        f"and people using ONLY the exact numbers provided (do not include timestamps)."
    )
    parsed, used_gemini = run_gemini_json_call(
        agent_name="CoordinatorAgent",
        system_prompt=SYSTEM_PROMPT,
        user_prompt=user_prompt,
        timeout_sec=12.0,
    )

    if used_gemini and isinstance(parsed, list):
        valid_items = [x for x in parsed if isinstance(x, dict) and x.get("order_id")]
        valid_items.sort(key=lambda x: int(x.get("priority_rank", 999)))
        for item in valid_items:
            oid = str(item["order_id"])
            if oid not in ranked_ids:
                ranked_ids.append(oid)
            if item.get("reason"):
                gemini_reasons[oid] = str(item["reason"]).strip()

    # Append any remaining approved pending orders in deterministic priority order so none are skipped
    for item in ordered_pending:
        if item["order_id"] not in ranked_ids:
            ranked_ids.append(item["order_id"])

    results: List[Dict[str, Any]] = list(preempt_results)
    for oid in ranked_ids:
        if len(results) >= max_dispatches:
            break
        if not any(v.status == VehicleStatus.IDLE for v in world.vehicles.values()):
            break
        res = dispatch_relief_order(
            order_id=oid,
            reason=gemini_reasons.get(oid, ""),
            used_gemini=used_gemini and bool(gemini_reasons.get(oid)),
        )
        if res.get("dispatched"):
            results.append(res)

    propose_plans_for_pending_orders()
    return results


def _remaining_distance_along_nodes(nodes_list: List[str]) -> float:
    total = 0.0
    for i in range(len(nodes_list) - 1):
        u, v = nodes_list[i], nodes_list[i + 1]
        if u == "__current__" or v == "__current__":
            continue
        edge = find_edge_between(world.edges, u, v)
        if edge:
            total += edge.distance_km
        elif u in world.nodes and v in world.nodes:
            nu, nv = world.nodes[u], world.nodes[v]
            total += haversine_km(nu.lat, nu.lng, nv.lat, nv.lng)
    return round(total, 2)


def _find_faster_free_vehicle_handoff(
    order: ReliefOrder,
    current_veh_id: str,
    current_detour_km: Optional[float],
) -> Optional[Tuple[Vehicle, str, List[str], float]]:
    """Check if an idle truck can fulfill the order significantly faster than the detoured route."""
    needed_units = order.items.total_units()
    best: Optional[Tuple[Vehicle, str, List[str], float]] = None

    eligible_whs = find_eligible_warehouses(world.warehouses, order.items)
    eligible_wh_ids = {w["warehouse_id"] for w in eligible_whs}
    if order.assigned_warehouse_id:
        eligible_wh_ids.add(order.assigned_warehouse_id)

    for alt in world.vehicles.values():
        if alt.id == current_veh_id or alt.status != VehicleStatus.IDLE:
            continue
        if alt.capacity < needed_units:
            continue

        for wh_id in eligible_wh_ids:
            wh = world.warehouses.get(wh_id)
            if not wh:
                continue
            route_info = compute_safe_delivery_route(alt.current_node, wh.node_id, order.target_node)
            if not route_info.get("reachable"):
                continue
            alt_km = float(route_info["total_distance_km"])
            if current_detour_km is None or (alt_km + 1.5 < current_detour_km):
                if best is None or alt_km < best[3]:
                    best = (alt, wh.id, route_info["route_nodes"], alt_km)

    return best


def replan_affected_deliveries(blocked_edge_ids: List[str], hazard_label: str) -> List[str]:
    """
    Immediately reroute any active EN_ROUTE vehicle from its CURRENT position (<5s SLA).
    Never calls Gemini (uses deterministic Dijkstra and caches/preserves clean reason text).
    """
    if not blocked_edge_ids:
        return []

    blocked_set = set(blocked_edge_ids)
    rerouted_orders: List[str] = []

    with world._lock:
        active_vehicles = [
            v
            for v in world.vehicles.values()
            if v.status == VehicleStatus.EN_ROUTE and v.assigned_order_id
        ]

        for veh in active_vehicles:
            order = world.orders.get(veh.assigned_order_id or "")
            if not order or len(veh.route_nodes) < 2:
                continue

            idx = veh.route_segment_index
            affected = False
            for i in range(idx, len(veh.route_nodes) - 1):
                u, v_node = veh.route_nodes[i], veh.route_nodes[i + 1]
                if u == "__current__" or v_node == "__current__":
                    continue
                edge = find_edge_between(world.edges, u, v_node)
                if edge and (edge.id in blocked_set or edge.blocked):
                    affected = True
                    break

            if not affected:
                continue

            cur_u = veh.route_nodes[idx]
            cur_v = veh.route_nodes[min(idx + 1, len(veh.route_nodes) - 1)]
            if cur_u == "__current__":
                candidate_anchors = [cur_v]
            else:
                cur_edge = find_edge_between(world.edges, cur_u, cur_v)
                if cur_edge and cur_edge.blocked:
                    candidate_anchors = [cur_u]
                else:
                    candidate_anchors = [cur_v, cur_u] if cur_v != cur_u else [cur_u]

            wh_id = order.assigned_warehouse_id
            wh_node = world.warehouses[wh_id].node_id if wh_id and wh_id in world.warehouses else None
            needs_warehouse_leg = bool(
                veh.phase == "Heading to warehouse" and wh_node and wh_node != order.target_node
            )
            phase_label = veh.phase or ("Heading to warehouse" if needs_warehouse_leg else "Delivering")

            old_remaining_km = _remaining_distance_along_nodes(veh.route_nodes[idx:])

            best_anchor: Optional[str] = None
            best_path: Optional[List[str]] = None
            best_total_km: Optional[float] = None

            for anchor in candidate_anchors:
                if anchor not in world.nodes:
                    continue
                anchor_obj = world.nodes[anchor]
                approach_km = haversine_km(veh.lat, veh.lng, anchor_obj.lat, anchor_obj.lng)
                if needs_warehouse_leg and wh_node:
                    info = compute_safe_delivery_route(anchor, wh_node, order.target_node)
                    if not info.get("reachable"):
                        continue
                    path = info["route_nodes"]
                    path_km = float(info["total_distance_km"])
                else:
                    res = compute_reroute_path(anchor, order.target_node)
                    if not res:
                        continue
                    path, path_km = res
                total_km = round(approach_km + path_km, 2)
                if best_total_km is None or total_km < best_total_km:
                    best_anchor = anchor
                    best_path = path
                    best_total_km = total_km

            much_slower = (
                best_total_km is None
                or best_total_km > min(old_remaining_km * 1.35, old_remaining_km + 3.5)
            )
            if much_slower:
                handoff = _find_faster_free_vehicle_handoff(order, veh.id, best_total_km)
                if handoff:
                    alt_veh, new_wh_id, alt_path, alt_km = handoff
                    old_veh_name = veh.name
                    old_wh_id = order.assigned_warehouse_id

                    if old_wh_id and old_wh_id != new_wh_id and old_wh_id in world.warehouses:
                        release_stock(world.warehouses[old_wh_id], order.items)
                        reserve_stock(world.warehouses[new_wh_id], order.items)
                        order.assigned_warehouse_id = new_wh_id

                    if best_anchor and best_anchor in world.nodes:
                        veh.current_node = best_anchor
                    veh.status = VehicleStatus.IDLE
                    veh.assigned_order_id = None
                    veh.pickup_node = None
                    veh.phase = ""
                    veh.route_nodes = []
                    veh.route_coords = []
                    veh.route_segment_index = 0
                    veh.segment_progress = 0.0
                    veh.total_distance_km = 0.0

                    order.assigned_vehicle_id = alt_veh.id
                    order.reroute_count += 1
                    new_wh_name = world.warehouses[new_wh_id].name
                    new_wh_node = world.warehouses[new_wh_id].node_id
                    reason = (
                        f"Detour for {old_veh_name} was too slow ({best_total_km if best_total_km is not None else 'blocked'} km vs "
                        f"{old_remaining_km} km original) after {hazard_label}; CoordinatorAgent handed order to idle "
                        f"{alt_veh.name} (cap {alt_veh.capacity}) from {new_wh_name} ({alt_km} km safe path)."
                    )
                    order.coordinator_reason = reason
                    order.agent_trace.append(f"CoordinatorAgent (Handoff): {reason}")
                    world.assign_vehicle_route(
                        alt_veh.id,
                        order.id,
                        alt_path,
                        alt_km,
                        pickup_node=new_wh_node,
                    )

                    world.add_event(
                        agent="CoordinatorAgent",
                        action="vehicle_handoff",
                        detail=reason,
                        level="warning",
                        order_id=order.id,
                    )
                    rerouted_orders.append(order.id)
                    continue

            if best_path is not None and best_total_km is not None and best_anchor is not None:
                order.reroute_count += 1
                anchor_obj = world.nodes[best_anchor]
                dist_from_anchor = haversine_km(veh.lat, veh.lng, anchor_obj.lat, anchor_obj.lng)
                if dist_from_anchor > 0.03:
                    veh.route_nodes = ["__current__", *best_path]
                    veh.route_coords = [[veh.lat, veh.lng], *route_coordinates(world.nodes, best_path)]
                else:
                    veh.route_nodes = best_path
                    veh.route_coords = route_coordinates(world.nodes, best_path)
                    veh.current_node = best_anchor
                    veh.lat = anchor_obj.lat
                    veh.lng = anchor_obj.lng

                veh.route_segment_index = 0
                veh.segment_progress = 0.0
                veh.total_distance_km = best_total_km
                order.route_nodes = best_path
                order.route_distance_km = best_total_km

                reason = (
                    f"Rerouted {veh.name} ({phase_label}) from current position via {' -> '.join(best_path)} "
                    f"({best_total_km} km safe detour vs {old_remaining_km} km original) after {hazard_label}."
                )
                order.coordinator_reason = reason
                order.agent_trace.append(f"RouteAgent (Reroute #{order.reroute_count}): {reason}")
                world.state_version += 1

                world.add_event(
                    agent="RouteAgent",
                    action="vehicle_rerouted",
                    detail=reason,
                    level="warning",
                    order_id=order.id,
                )
                world.add_event(
                    agent="CoordinatorAgent",
                    action="replan_confirmed",
                    detail=f"Updated active delivery ({phase_label}) for {order.location_name} ({best_total_km} km safe path).",
                    level="info",
                    order_id=order.id,
                )
                rerouted_orders.append(order.id)
            else:
                veh.status = VehicleStatus.BLOCKED
                order.status = OrderStatus.BLOCKED
                reason = (
                    f"{veh.name} blocked near {veh.current_node}: no safe detour or free vehicle "
                    f"to reach {order.location_name} after {hazard_label}."
                )
                order.coordinator_reason = reason
                order.agent_trace.append(f"RouteAgent: {reason}")
                world.state_version += 1
                world.add_event(
                    agent="RouteAgent",
                    action="corridor_isolated",
                    detail=reason,
                    level="danger",
                    order_id=order.id,
                )

    return rerouted_orders
