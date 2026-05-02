"""
Urban network model — a weighted directed graph representing the city grid.

Design choices:
- 12x12 grid = 144 intersections, ~576 directed road segments
- Arterial roads every 3 blocks (rows/cols 0, 3, 6, 9, 11) — like boulevards
- Collector roads every other block — like avenues
- Local roads everywhere else — residential streets
- Distances vary: arterials are longer segments (250m), locals shorter (150m)
- All roads are bidirectional (two directed edges per connection)
"""

from __future__ import annotations

import networkx as nx

from rescuesync.models.types import Intersection, RoadSegment, RoadType

GRID_SIZE = 12

# Rows and columns that are arterial roads (major boulevards)
ARTERIAL_INDICES = {0, 3, 6, 9, 11}

# Rows and columns that are collector roads
COLLECTOR_INDICES = {1, 4, 7, 10}

ROAD_CONFIGS = {
    RoadType.ARTERIAL:  {"distance_m": 250.0, "speed_limit_kmh": 50.0, "capacity": 40},
    RoadType.COLLECTOR: {"distance_m": 200.0, "speed_limit_kmh": 40.0, "capacity": 25},
    RoadType.LOCAL:     {"distance_m": 150.0, "speed_limit_kmh": 30.0, "capacity": 15},
}


def classify_road(from_node: tuple[int, int], to_node: tuple[int, int]) -> RoadType:
    """Classify a road segment based on the grid positions of its endpoints."""
    r1, c1 = from_node
    r2, c2 = to_node

    # Horizontal segment: road type determined by the row
    if r1 == r2:
        row = r1
        if row in ARTERIAL_INDICES:
            return RoadType.ARTERIAL
        if row in COLLECTOR_INDICES:
            return RoadType.COLLECTOR
        return RoadType.LOCAL

    # Vertical segment: road type determined by the column
    if c1 == c2:
        col = c1
        if col in ARTERIAL_INDICES:
            return RoadType.ARTERIAL
        if col in COLLECTOR_INDICES:
            return RoadType.COLLECTOR
        return RoadType.LOCAL

    return RoadType.LOCAL


def build_urban_network() -> nx.DiGraph:
    """
    Build the 12x12 urban grid as a directed graph.

    Returns a NetworkX DiGraph where:
    - Nodes are (row, col) tuples with Intersection metadata
    - Edges have RoadSegment metadata (distance, speed, capacity, type)
    """
    G = nx.DiGraph()

    # Create intersections
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            node_id = (r, c)
            is_arterial = r in ARTERIAL_INDICES and c in ARTERIAL_INDICES
            intersection = Intersection(
                node_id=node_id,
                name=f"INT-{r:02d}-{c:02d}",
                is_arterial_crossing=is_arterial,
            )
            G.add_node(node_id, data=intersection)

    # Create bidirectional road segments
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            neighbors = []
            if r > 0:
                neighbors.append((r - 1, c))
            if r < GRID_SIZE - 1:
                neighbors.append((r + 1, c))
            if c > 0:
                neighbors.append((r, c - 1))
            if c < GRID_SIZE - 1:
                neighbors.append((r, c + 1))

            for neighbor in neighbors:
                road_type = classify_road((r, c), neighbor)
                config = ROAD_CONFIGS[road_type]
                segment = RoadSegment(
                    from_node=(r, c),
                    to_node=neighbor,
                    road_type=road_type,
                    **config,
                )
                G.add_edge(
                    (r, c),
                    neighbor,
                    segment=segment,
                    weight=segment.base_travel_time_s,
                )

    return G


def get_network_stats(G: nx.DiGraph) -> dict:
    """Return summary statistics about the network."""
    segments = [G.edges[e]["segment"] for e in G.edges]
    arterial = sum(1 for s in segments if s.road_type == RoadType.ARTERIAL)
    collector = sum(1 for s in segments if s.road_type == RoadType.COLLECTOR)
    local = sum(1 for s in segments if s.road_type == RoadType.LOCAL)

    return {
        "intersections": G.number_of_nodes(),
        "road_segments": G.number_of_edges(),
        "arterial_segments": arterial,
        "collector_segments": collector,
        "local_segments": local,
        "arterial_crossings": sum(
            1 for n in G.nodes if G.nodes[n]["data"].is_arterial_crossing
        ),
    }
