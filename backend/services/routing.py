from __future__ import annotations

import heapq
import math
from typing import Dict, List, Optional, Tuple

from backend.models import HazardZone, RoadEdge, RoadNode


EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Deterministic great-circle distance in kilometers."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlng / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def point_to_segment_distance_km(
    plat: float,
    plng: float,
    alat: float,
    alng: float,
    blat: float,
    blng: float,
) -> float:
    """Approximate minimum distance in km from point P to segment AB using local equirectangular projection."""
    cos_lat = math.cos(math.radians(plat))
    kx = 111.320 * cos_lat
    ky = 110.574

    px, py = plng * kx, plat * ky
    ax, ay = alng * kx, alat * ky
    bx, by = blng * kx, blat * ky

    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0:
        return math.hypot(px - ax, py - ay)

    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def edge_intersects_hazard(
    edge: RoadEdge,
    nodes: Dict[str, RoadNode],
    hazard: HazardZone,
) -> bool:
    """Return True if any part of the road edge passes inside the hazard radius."""
    a = nodes.get(edge.from_node)
    b = nodes.get(edge.to_node)
    if not a or not b:
        return False
    dist_km = point_to_segment_distance_km(
        hazard.lat, hazard.lng, a.lat, a.lng, b.lat, b.lng
    )
    return dist_km <= (hazard.radius_m / 1000.0)


def build_adjacency(
    nodes: Dict[str, RoadNode],
    edges: Dict[str, RoadEdge],
) -> Dict[str, List[Tuple[str, float, str]]]:
    """Build undirected adjacency list of open edges: node_id -> [(neighbor_id, distance_km, edge_id)]."""
    adj: Dict[str, List[Tuple[str, float, str]]] = {nid: [] for nid in nodes}
    for edge in edges.values():
        if edge.blocked:
            continue
        if edge.from_node in adj and edge.to_node in adj:
            adj[edge.from_node].append((edge.to_node, edge.distance_km, edge.id))
            adj[edge.to_node].append((edge.from_node, edge.distance_km, edge.id))
    return adj


def dijkstra_shortest_path(
    nodes: Dict[str, RoadNode],
    edges: Dict[str, RoadEdge],
    start_node_id: str,
    target_node_id: str,
) -> Optional[Tuple[List[str], float]]:
    """Deterministic Dijkstra shortest safe path skipping all blocked road edges."""
    if start_node_id not in nodes or target_node_id not in nodes:
        return None
    if start_node_id == target_node_id:
        return ([start_node_id], 0.0)

    adj = build_adjacency(nodes, edges)
    dist: Dict[str, float] = {start_node_id: 0.0}
    prev: Dict[str, str] = {}
    heap: List[Tuple[float, str]] = [(0.0, start_node_id)]

    while heap:
        cur_d, u = heapq.heappop(heap)
        if cur_d > dist.get(u, float("inf")):
            continue
        if u == target_node_id:
            break
        for v, weight, _edge_id in adj.get(u, []):
            nd = cur_d + weight
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                prev[v] = u
                heapq.heappush(heap, (nd, v))

    if target_node_id not in dist:
        return None

    path: List[str] = []
    cur: Optional[str] = target_node_id
    while cur is not None:
        path.append(cur)
        cur = prev.get(cur)
    path.reverse()
    return (path, round(dist[target_node_id], 2))


def find_edge_between(
    edges: Dict[str, RoadEdge],
    node_a: str,
    node_b: str,
) -> Optional[RoadEdge]:
    """Return the edge connecting node_a and node_b if one exists."""
    for edge in edges.values():
        if (edge.from_node == node_a and edge.to_node == node_b) or (
            edge.from_node == node_b and edge.to_node == node_a
        ):
            return edge
    return None


def nearest_node(nodes: Dict[str, RoadNode], lat: float, lng: float) -> RoadNode:
    """Return the closest RoadNode to the given coordinates."""
    return min(nodes.values(), key=lambda n: haversine_km(lat, lng, n.lat, n.lng))


def route_coordinates(nodes: Dict[str, RoadNode], path: List[str]) -> List[List[float]]:
    """Convert a list of node IDs to [[lat, lng], ...] coordinates."""
    return [[nodes[nid].lat, nodes[nid].lng] for nid in path if nid in nodes]
