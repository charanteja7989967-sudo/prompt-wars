from __future__ import annotations

import json
import threading
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.config import DATA_FILE, VEHICLE_SIM_TIME_SCALE, VEHICLE_SPEED_KMH, get_gemini_api_key
from backend.models import (
    AgentEvent,
    Camp,
    HazardZone,
    ItemBundle,
    MedicalUrgency,
    OrderStatus,
    ReliefOrder,
    RoadEdge,
    RoadNode,
    Vehicle,
    VehicleStatus,
    Warehouse,
    WeatherStatus,
    utc_now_iso,
)
from backend.services.inventory import commit_delivery
from backend.services.routing import find_edge_between, haversine_km, route_coordinates


class WorldState:
    """In-memory Bengaluru disaster relief world state seeded from JSON."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._snapshot_cache: Optional[Tuple[int, Dict[str, Any]]] = None
        self._snapshot_json_cache: Optional[Tuple[int, str]] = None
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []
        self.city: str = "Bengaluru"
        self.center: List[float] = [12.9716, 77.5946]
        self.nodes: Dict[str, RoadNode] = {}
        self.edges: Dict[str, RoadEdge] = {}
        self.warehouses: Dict[str, Warehouse] = {}
        self.vehicles: Dict[str, Vehicle] = {}
        self.camps: Dict[str, Camp] = {}
        self.orders: Dict[str, ReliefOrder] = {}
        self.hazards: Dict[str, HazardZone] = {}
        self.events: List[AgentEvent] = []
        self.weather: WeatherStatus = WeatherStatus()
        self.auto_mode: bool = True
        self.gemini_working: bool = bool(get_gemini_api_key())
        self.gemini_status_label: str = "Gemini" if self.gemini_working else "Fallback"
        self.state_version: int = 0
        self.load_seed()

    def set_auto_mode(self, enabled: bool) -> None:
        with self._lock:
            self.auto_mode = enabled
            if not enabled:
                for order in self.orders.values():
                    if order.status == OrderStatus.PENDING and order.approval_status == "approved":
                        order.approval_status = "pending_approval"
            self.state_version += 1
        self.add_event(
            agent="System",
            action="mode_changed",
            detail=f"Dispatch mode switched to {'AUTO' if enabled else 'APPROVE (manual Accept/Reject)'}.",
            level="info",
        )

    def accept_order(self, order_id: str) -> Optional[ReliefOrder]:
        with self._lock:
            order = self.orders.get(order_id)
            if not order or order.status in (OrderStatus.DELIVERED, OrderStatus.REJECTED):
                return None
            order.approval_status = "approved"
            self.state_version += 1
        self.add_event(
            agent="CoordinatorAgent",
            action="order_accepted",
            detail=f"Operator accepted order for {order.location_name} ({order.people} people).",
            level="info",
            order_id=order.id,
        )
        return order

    def reject_order(self, order_id: str) -> Optional[ReliefOrder]:
        with self._lock:
            order = self.orders.get(order_id)
            if not order or order.status in (OrderStatus.DELIVERED, OrderStatus.IN_TRANSIT):
                return None
            order.approval_status = "rejected"
            order.status = OrderStatus.REJECTED
            self.state_version += 1
        self.add_event(
            agent="CoordinatorAgent",
            action="order_rejected",
            detail=f"Operator rejected order for {order.location_name}.",
            level="warning",
            order_id=order.id,
        )
        return order

    def set_gemini_status(self, working: bool, detail: Optional[str] = None) -> None:
        """Update the cached Gemini status; only bumps state_version when the value actually changes."""
        with self._lock:
            if self.gemini_working != working:
                self.gemini_working = working
                self.gemini_status_label = "Gemini" if working else "Fallback"
                self.state_version += 1
        if detail:
            self.add_event(
                agent="System",
                action="gemini_verified" if working else "gemini_unavailable",
                detail=detail,
                level="success" if working else "warning",
                used_gemini=working,
            )

    def load_seed(self) -> None:
        with self._lock:
            raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            self.city = raw.get("city", "Bengaluru")
            self.center = raw.get("center", [12.9716, 77.5946])

            self.nodes = {n["id"]: RoadNode(**n) for n in raw["nodes"]}
            self.edges = {e["id"]: RoadEdge(**e) for e in raw["edges"]}
            self.warehouses = {w["id"]: Warehouse(**w) for w in raw["warehouses"]}
            self.vehicles = {v["id"]: Vehicle(**v) for v in raw["vehicles"]}
            self.camps = {c["id"]: Camp(**c) for c in raw["camps"]}
            self.orders = {}
            self.hazards = {}
            self.events = []
            self.weather = WeatherStatus()
            self.state_version += 1

            self.add_event(
                agent="System",
                action="world_seeded",
                detail=(
                    f"Loaded {self.city} grid: {len(self.nodes)} road nodes, "
                    f"{len(self.edges)} edges, {len(self.warehouses)} warehouses, "
                    f"{len(self.vehicles)} vehicles, {len(self.camps)} relief camps."
                ),
                level="info",
            )

    def add_event(
        self,
        agent: str,
        action: str,
        detail: str,
        level: str = "info",
        used_gemini: bool = False,
        order_id: Optional[str] = None,
    ) -> AgentEvent:
        with self._lock:
            event = AgentEvent(
                id=f"evt-{uuid.uuid4().hex[:8]}",
                timestamp=utc_now_iso(),
                agent=agent,
                action=action,
                detail=detail,
                level=level,
                used_gemini=used_gemini,
                order_id=order_id,
            )
            self.events.append(event)
            if len(self.events) > 250:
                self.events = self.events[-250:]
            self.state_version += 1
            return event

    def seed_camp_orders(self) -> List[ReliefOrder]:
        """Create initial relief orders from the 8 Bengaluru camps that lack active orders."""
        urgency_map = {
            "camp-bellandur": MedicalUrgency.CRITICAL,
            "camp-marathahalli": MedicalUrgency.HIGH,
            "camp-koramangala": MedicalUrgency.HIGH,
            "camp-hebbal": MedicalUrgency.HIGH,
            "camp-jayanagar": MedicalUrgency.MEDIUM,
            "camp-indiranagar": MedicalUrgency.MEDIUM,
            "camp-yelahanka": MedicalUrgency.MEDIUM,
            "camp-hsr": MedicalUrgency.LOW,
        }
        created: List[ReliefOrder] = []
        with self._lock:
            existing_camp_ids = {
                o.camp_id
                for o in self.orders.values()
                if o.camp_id and o.status not in (OrderStatus.DELIVERED, OrderStatus.REJECTED)
            }
            for camp in self.camps.values():
                if camp.id in existing_camp_ids:
                    continue
                order = ReliefOrder(
                    id=f"ord-{uuid.uuid4().hex[:6]}",
                    camp_id=camp.id,
                    location_name=camp.name,
                    target_node=camp.node_id,
                    items=ItemBundle(**camp.needs.to_dict()),
                    people=camp.people,
                    medical_urgency=urgency_map.get(camp.id, MedicalUrgency.MEDIUM),
                    source="camp_seed",
                    approval_status="approved" if self.auto_mode else "pending_approval",
                )
                self.orders[order.id] = order
                created.append(order)
            if created:
                self.state_version += 1
                self.add_event(
                    agent="System",
                    action="camp_orders_seeded",
                    detail=f"Queued {len(created)} relief camp orders for agent coordination.",
                    level="info",
                )
        return created

    def assign_vehicle_route(
        self,
        vehicle_id: str,
        order_id: str,
        route_nodes: List[str],
        total_distance_km: float,
        pickup_node: Optional[str] = None,
    ) -> None:
        with self._lock:
            vehicle = self.vehicles[vehicle_id]
            order = self.orders[order_id]
            coords = route_coordinates(self.nodes, route_nodes)
            vehicle.assigned_order_id = order_id
            vehicle.route_nodes = list(route_nodes)
            vehicle.route_coords = coords
            vehicle.route_segment_index = 0
            vehicle.segment_progress = 0.0
            vehicle.total_distance_km = total_distance_km
            if len(route_nodes) >= 1 and route_nodes[0] in self.nodes:
                start_n = self.nodes[route_nodes[0]]
                vehicle.current_node = start_n.id
                vehicle.lat = start_n.lat
                vehicle.lng = start_n.lng
            if pickup_node is None and order.assigned_warehouse_id and order.assigned_warehouse_id in self.warehouses:
                pickup_node = self.warehouses[order.assigned_warehouse_id].node_id
            vehicle.pickup_node = pickup_node
            phase = (
                "Heading to warehouse"
                if pickup_node and vehicle.current_node != pickup_node
                else "Delivering"
            )
            vehicle.phase = phase
            vehicle.status = VehicleStatus.EN_ROUTE

            order.status = OrderStatus.IN_TRANSIT
            order.delivery_phase = phase
            order.route_nodes = list(route_nodes)
            order.route_distance_km = total_distance_km
            self.state_version += 1

    def tick_vehicles(self, dt_seconds: float) -> Tuple[bool, int]:
        """Advance all en-route vehicles smoothly along their route coordinates.
        Returns (state_changed, deliveries_completed_count).
        """
        changed = False
        completed = 0
        with self._lock:
            step_km_budget = VEHICLE_SPEED_KMH * VEHICLE_SIM_TIME_SCALE * (dt_seconds / 3600.0)
            for vehicle in self.vehicles.values():
                if vehicle.status != VehicleStatus.EN_ROUTE:
                    continue
                if not vehicle.route_coords:
                    continue

                if len(vehicle.route_coords) == 1:
                    self._complete_delivery(vehicle)
                    changed = True
                    completed += 1
                    continue

                remaining_km = step_km_budget
                while remaining_km > 0 and vehicle.status == VehicleStatus.EN_ROUTE:
                    idx = vehicle.route_segment_index
                    if idx >= len(vehicle.route_coords) - 1:
                        self._complete_delivery(vehicle)
                        changed = True
                        completed += 1
                        break

                    c_a = vehicle.route_coords[idx]
                    c_b = vehicle.route_coords[idx + 1]
                    node_a_id = vehicle.route_nodes[idx] if idx < len(vehicle.route_nodes) else ""
                    node_b_id = vehicle.route_nodes[idx + 1] if idx + 1 < len(vehicle.route_nodes) else ""

                    edge = (
                        find_edge_between(self.edges, node_a_id, node_b_id)
                        if node_a_id and node_b_id and node_a_id != "__current__" and node_b_id != "__current__"
                        else None
                    )
                    seg_km = edge.distance_km if edge else haversine_km(c_a[0], c_a[1], c_b[0], c_b[1])
                    seg_km = max(0.08, seg_km)

                    dist_left_in_seg = (1.0 - vehicle.segment_progress) * seg_km
                    if remaining_km >= dist_left_in_seg:
                        remaining_km -= dist_left_in_seg
                        vehicle.route_segment_index += 1
                        vehicle.segment_progress = 0.0
                        if node_b_id and node_b_id != "__current__" and node_b_id in self.nodes:
                            vehicle.current_node = node_b_id
                            if (
                                vehicle.phase == "Heading to warehouse"
                                and vehicle.pickup_node
                                and node_b_id == vehicle.pickup_node
                            ):
                                vehicle.phase = "Delivering"
                                if vehicle.assigned_order_id and vehicle.assigned_order_id in self.orders:
                                    ord_obj = self.orders[vehicle.assigned_order_id]
                                    ord_obj.delivery_phase = "Delivering"
                                    self.add_event(
                                        agent="FleetAgent",
                                        action="cargo_picked_up",
                                        detail=(
                                            f"{vehicle.name} picked up supplies at {self.nodes[node_b_id].name}; "
                                            f"now delivering to {ord_obj.location_name}."
                                        ),
                                        level="info",
                                        order_id=ord_obj.id,
                                    )
                        vehicle.lat = c_b[0]
                        vehicle.lng = c_b[1]
                        if vehicle.route_segment_index >= len(vehicle.route_coords) - 1:
                            self._complete_delivery(vehicle)
                            changed = True
                            completed += 1
                            break
                    else:
                        vehicle.segment_progress += remaining_km / seg_km
                        remaining_km = 0.0
                        t = vehicle.segment_progress
                        vehicle.lat = round(c_a[0] + (c_b[0] - c_a[0]) * t, 6)
                        vehicle.lng = round(c_a[1] + (c_b[1] - c_a[1]) * t, 6)
                    changed = True

            if changed:
                self.state_version += 1
        return changed, completed

    def _complete_delivery(self, vehicle: Vehicle) -> None:
        order_id = vehicle.assigned_order_id
        dest_node = self.nodes.get(vehicle.route_nodes[-1]) if vehicle.route_nodes else None
        if dest_node:
            vehicle.current_node = dest_node.id
            vehicle.lat = dest_node.lat
            vehicle.lng = dest_node.lng

        if order_id and order_id in self.orders:
            order = self.orders[order_id]
            if order.assigned_warehouse_id and order.assigned_warehouse_id in self.warehouses:
                commit_delivery(self.warehouses[order.assigned_warehouse_id], order.items)
            order.status = OrderStatus.DELIVERED
            order.delivery_phase = "Delivered"
            if order.camp_id and order.camp_id in self.camps:
                camp = self.camps[order.camp_id]
                camp.needs = ItemBundle(
                    water=max(0, camp.needs.water - order.items.water),
                    food=max(0, camp.needs.food - order.items.food),
                    medicine=max(0, camp.needs.medicine - order.items.medicine),
                    blankets=max(0, camp.needs.blankets - order.items.blankets),
                )
            self.add_event(
                agent="CoordinatorAgent",
                action="delivery_completed",
                detail=(
                    f"{vehicle.name} delivered relief supplies to {order.location_name} "
                    f"({order.items.total_units()} units for {order.people} people)."
                ),
                level="success",
                order_id=order.id,
            )

        vehicle.status = VehicleStatus.IDLE
        vehicle.assigned_order_id = None
        vehicle.pickup_node = None
        vehicle.phase = ""
        vehicle.route_nodes = []
        vehicle.route_coords = []
        vehicle.route_segment_index = 0
        vehicle.segment_progress = 0.0
        vehicle.total_distance_km = 0.0

    def snapshot(self) -> Dict[str, Any]:
        """Full world snapshot, rebuilt only when state_version changes (shared by all clients)."""
        with self._lock:
            if self._snapshot_cache is not None and self._snapshot_cache[0] == self.state_version:
                return self._snapshot_cache[1]
            snap = self._build_snapshot()
            self._snapshot_cache = (self.state_version, snap)
            return snap

    def snapshot_json(self) -> str:
        """JSON-encoded snapshot, serialized once per state_version for the SSE stream."""
        with self._lock:
            version = self.state_version
            if self._snapshot_json_cache is not None and self._snapshot_json_cache[0] == version:
                return self._snapshot_json_cache[1]
            payload = json.dumps(self.snapshot())
            self._snapshot_json_cache = (version, payload)
            return payload

    def _build_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            delivered_orders = [o for o in self.orders.values() if o.status == OrderStatus.DELIVERED]
            in_transit_orders = [o for o in self.orders.values() if o.status == OrderStatus.IN_TRANSIT]
            seen_people_keys = {}
            for o in delivered_orders:
                key = o.camp_id or o.id
                seen_people_keys[key] = max(seen_people_keys.get(key, 0), o.people)

            return {
                "city": self.city,
                "center": self.center,
                "state_version": self.state_version,
                "auto_mode": self.auto_mode,
                "gemini_configured": self.gemini_working,
                "gemini_status": self.gemini_status_label,
                "impact": {
                    "people_served": sum(seen_people_keys.values()),
                    "delivered": len(delivered_orders),
                    "in_transit": len(in_transit_orders),
                    "rerouted": sum(o.reroute_count for o in self.orders.values()),
                },
                "nodes": [n.model_dump() for n in self.nodes.values()],
                "edges": [e.model_dump(by_alias=True) for e in self.edges.values()],
                "warehouses": [w.model_dump() for w in self.warehouses.values()],
                "vehicles": [v.model_dump() for v in self.vehicles.values()],
                "camps": [c.model_dump() for c in self.camps.values()],
                "orders": [o.model_dump() for o in self.orders.values()],
                "hazards": [h.model_dump() for h in self.hazards.values()],
                "events": [ev.model_dump() for ev in reversed(self.events[-80:])],
                "weather": self.weather.model_dump(),
            }


world = WorldState()
