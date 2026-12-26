from __future__ import annotations

from dataclasses import dataclass, field

from satisfactory_calc.graph.styling import est_pill_width, truncate

# --- Constantes géométriques ---
NODE_W = 196.0
NODE_MIN_H = 82.0
NODE_GAP_Y = 28.0
PORT_PITCH = 24.0
V_LANE_SPACING = 14.0
V_LANE_CLEARANCE = 26.0
H_TRACK_PITCH = 18.0
NODE_BUS_PAD = 18.0
SINK_GAP_Y = 58.0
CORNER_R = 7.0
HEADER_H = 42.0
MARGIN_X = 36.0
MARGIN_TOP = 24.0
MARGIN_BOTTOM = 36.0
PILL_H = 18.0


@dataclass
class Node:
    key: str
    node_idx: int
    dom_id: str
    col: int
    kind: str  # "input" | "step" | "output" | "byproduct" | "sink"
    clickable: bool
    fill: str
    stroke: str
    stroke_dash: str = ""
    tag_text: str = ""
    tag_color: str = "#9ca3af"
    title_lines: list[str] = field(default_factory=list)
    sub_lines: list[str] = field(default_factory=list)
    extra_text: str = ""
    extra_color: str = "#4ade80"
    sort_group: int = 0
    sort_name: str = ""
    x: float = 0.0
    y: float = 0.0
    w: float = NODE_W
    h: float = NODE_MIN_H
    in_edges: list[Edge] = field(default_factory=list)
    out_edges: list[Edge] = field(default_factory=list)

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0


@dataclass
class Edge:
    edge_idx: int
    src: Node
    dst: Node
    item_name: str
    rate_str: str
    color: str
    y_src: float = 0.0
    y_dst: float = 0.0
    y_bus: float | None = None
    gap_left: int = 0
    lane_left: int | None = None
    gap_right: int | None = None
    lane_right: int | None = None
    is_long: bool = False
    is_backward: bool = False
    is_sink: bool = False

    @property
    def pill_item(self) -> str:
        return truncate(self.item_name, 20)

    @property
    def pill_w(self) -> float:
        return est_pill_width(self.pill_item, self.rate_str)


@dataclass
class VSeg:
    edge: Edge
    side: str  # "left" | "right"
    y1: float
    y2: float

    @property
    def y_min(self) -> float:
        return min(self.y1, self.y2)

    @property
    def y_max(self) -> float:
        return max(self.y1, self.y2)


@dataclass
class GraphLayout:
    col_specs: list[tuple[str, str, str, bool]]
    cols: list[list[Node]]
    edges: list[Edge]
    sink_node: Node | None
    step_idx_to_id: dict[int, str]


@dataclass
class RoutedGraph:
    col_specs: list[tuple[str, str, str, bool]]
    col_x: list[float]
    gap_lanes_x0: dict[int, float]
    all_nodes: list[Node]
    edges: list[Edge]
    sink_node: Node | None
    step_idx_to_id: dict[int, str]
    total_w: float
    total_h: float
    main_bottom_shifted: float

    def lane_x(self, gap_idx: int, lane_idx: int) -> float:
        return self.gap_lanes_x0[gap_idx] + lane_idx * V_LANE_SPACING