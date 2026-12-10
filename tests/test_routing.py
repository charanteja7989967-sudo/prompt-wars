"""Route Agent services: Dijkstra shortest safe paths and hazard geometry."""
from __future__ import annotations

from backend.models import HazardZone
from backend.services.routing import (
    dijkstra_shortest_path,
    edge_intersects_hazard,
    find_edge_between,
    haversine_km,
    nearest_node,
    route_coordinates,
)


def test_haversine_known_distance():
    # MG Road to Whitefield is roughly 16 km as the crow flies.
    assert 14 < haversine_km(12.9756, 77.6066, 12.9698, 77.7500) < 17
    assert haversine_km(12.97, 77.59, 12.97, 77.59) == 0


def test_dijkstra_same_node(fresh_world):
    node = next(iter(fresh_world.nodes))
    assert dijkstra_shortest_path(fresh_world.nodes, fresh_world.edges, node, node) == ([node], 0.0)


def test_dijkstra_unknown_node_returns_none(fresh_world):
    first = next(iter(fresh_world.nodes))
    assert dijkstra_shortest_path(fresh_world.nodes, fresh_world.edges, first, "nope") is None


def test_dijkstra_path_is_connected_and_distance_matches(fresh_world):
    nodes, edges = fresh_world.nodes, fresh_world.edges
    ids = list(nodes)
    path, dist = dijkstra_shortest_path(nodes, edges, ids[0], ids[-1])
    assert path[0] == ids[0] and path[-1] == ids[-1]
    total = 0.0
    for a, b in zip(path, path[1:]):
        edge = find_edge_between(edges, a, b)
        assert edge is not None and not edge.blocked
        total += edge.distance_km
    assert abs(total - dist) < 0.05


def test_dijkstra_avoids_blocked_edges(fresh_world):
    nodes, edges = fresh_world.nodes, fresh_world.edges
    ids = list(nodes)
    path, dist = dijkstra_shortest_path(nodes, edges, ids[0], ids[-1])
    blocked = find_edge_between(edges, path[0], path[1])
    blocked.blocked = True
    result = dijkstra_shortest_path(nodes, edges, ids[0], ids[-1])
    if result is not None:
        new_path, new_dist = result
        assert new_dist >= dist
        pairs = set(zip(new_path, new_path[1:]))
        assert (blocked.from_node, blocked.to_node) not in pairs
        assert (blocked.to_node, blocked.from_node) not in pairs


def test_dijkstra_unreachable_when_isolated(fresh_world):
    nodes, edges = fresh_world.nodes, fresh_world.edges
    target = list(nodes)[-1]
    for edge in edges.values():
        if target in (edge.from_node, edge.to_node):
            edge.blocked = True
    assert dijkstra_shortest_path(nodes, edges, list(nodes)[0], target) is None


def test_hazard_intersection(fresh_world):
    edge = next(iter(fresh_world.edges.values()))
    a = fresh_world.nodes[edge.from_node]
    on_edge = HazardZone(id="h1", type="flood", name="t", lat=a.lat, lng=a.lng, radius_m=50, description="")
    far_away = HazardZone(id="h2", type="flood", name="t", lat=0.0, lng=0.0, radius_m=50, description="")
    assert edge_intersects_hazard(edge, fresh_world.nodes, on_edge)
    assert not edge_intersects_hazard(edge, fresh_world.nodes, far_away)


def test_nearest_node_and_coordinates(fresh_world):
    node = next(iter(fresh_world.nodes.values()))
    assert nearest_node(fresh_world.nodes, node.lat, node.lng).id == node.id
    assert route_coordinates(fresh_world.nodes, [node.id, "missing"]) == [[node.lat, node.lng]]
