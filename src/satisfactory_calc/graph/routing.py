from __future__ import annotations

from satisfactory_calc.graph.models import (
    CORNER_R,
    H_TRACK_PITCH,
    HEADER_H,
    MARGIN_BOTTOM,
    MARGIN_TOP,
    MARGIN_X,
    NODE_BUS_PAD,
    NODE_W,
    PORT_PITCH,
    SINK_GAP_Y,
    V_LANE_CLEARANCE,
    V_LANE_SPACING,
    GraphLayout,
    Node,
    RoutedGraph,
    VSeg,
)


def assign_vertical_lanes(segs: list[VSeg]) -> int:
    """Assigne des pistes verticales sans chevauchement (garde minimale V_LANE_CLEARANCE)."""
    if not segs:
        return 0

    def _sort_key(s: VSeg) -> tuple[int, float, float]:
        if s.y2 > s.y1:
            return (0, -s.y1, s.y2)
        return (1, s.y1, -s.y2)

    ordered = sorted(segs, key=_sort_key)
    lanes: list[list[tuple[float, float]]] = []

    for seg in ordered:
        lo, hi = seg.y_min, seg.y_max
        chosen: int | None = None
        for idx, occupied in enumerate(lanes):
            if all((hi + V_LANE_CLEARANCE <= a) or (lo >= b + V_LANE_CLEARANCE) for a, b in occupied):
                chosen = idx
                occupied.append((lo, hi))
                break
        if chosen is None:
            chosen = len(lanes)
            lanes.append([(lo, hi)])

        if seg.side == "left":
            seg.edge.lane_left = chosen
        else:
            seg.edge.lane_right = chosen

    return len(lanes)


def find_horizontal_track(
    span_lo: int,
    span_hi: int,
    pref_y: float,
    allow_middle: bool,
    cols: list[list[Node]],
    h_tracks: list[tuple[int, int, float]],
    global_min_y: float,
    global_max_y: float,
) -> float:
    """Trouve une ordonnée y libre pour un segment horizontal sans traverser de carte."""
    used_ys = [ty for (a, b, ty) in h_tracks if not (span_hi < a or span_lo > b)]

    def _is_track_free(y: float) -> bool:
        return all(abs(y - ty) >= H_TRACK_PITCH for ty in used_ys)

    if allow_middle and span_lo <= span_hi:
        blocked: list[tuple[float, float]] = []
        for c in range(span_lo, span_hi + 1):
            for n in cols[c]:
                blocked.append((n.y - NODE_BUS_PAD, n.y + n.h + NODE_BUS_PAD))
        blocked.sort()
        merged: list[tuple[float, float]] = []
        for a, b in blocked:
            if not merged or a > merged[-1][1]:
                merged.append((a, b))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))

        candidates: list[float] = []
        for i in range(len(merged) - 1):
            gap_a = merged[i][1]
            gap_b = merged[i + 1][0]
            if gap_b - gap_a >= 4.0:
                if gap_a <= pref_y <= gap_b and _is_track_free(pref_y):
                    candidates.append(pref_y)
                y_cur = gap_a
                while y_cur <= gap_b + 0.1:
                    if _is_track_free(y_cur):
                        candidates.append(y_cur)
                    y_cur += H_TRACK_PITCH
                mid = (gap_a + gap_b) / 2.0
                if _is_track_free(mid):
                    candidates.append(mid)

        if candidates:
            best = min(candidates, key=lambda y: abs(y - pref_y))
            h_tracks.append((span_lo, span_hi, best))
            return best

    top_start = global_min_y - NODE_BUS_PAD - 8.0
    bot_start = global_max_y + NODE_BUS_PAD + 8.0

    y_top = top_start
    while not _is_track_free(y_top):
        y_top -= H_TRACK_PITCH

    y_bot = bot_start
    while not _is_track_free(y_bot):
        y_bot += H_TRACK_PITCH

    chosen = y_top if abs(y_top - pref_y) <= abs(y_bot - pref_y) else y_bot
    h_tracks.append((span_lo, span_hi, chosen))
    return chosen


def build_orthogonal_path(pts: list[tuple[float, float]], corner_r: float = CORNER_R) -> str:
    """Construit un chemin SVG orthogonal avec coins arrondis propres."""
    cleaned: list[tuple[float, float]] = []
    for p in pts:
        if not cleaned or abs(p[0] - cleaned[-1][0]) > 0.25 or abs(p[1] - cleaned[-1][1]) > 0.25:
            cleaned.append(p)

    simplified: list[tuple[float, float]] = []
    for p in cleaned:
        while len(simplified) >= 2:
            p0, p1 = simplified[-2], simplified[-1]
            same_x = abs(p0[0] - p1[0]) < 0.25 and abs(p1[0] - p[0]) < 0.25
            same_y = abs(p0[1] - p1[1]) < 0.25 and abs(p1[1] - p[1]) < 0.25
            if same_x or same_y:
                simplified.pop()
            else:
                break
        simplified.append(p)

    if len(simplified) < 2:
        return ""
    if len(simplified) == 2:
        (x0, y0), (x1, y1) = simplified
        return f"M {x0:.1f} {y0:.1f} L {x1:.1f} {y1:.1f}"

    cmds = [f"M {simplified[0][0]:.1f} {simplified[0][1]:.1f}"]
    for i in range(1, len(simplified) - 1):
        x0, y0 = simplified[i - 1]
        x1, y1 = simplified[i]
        x2, y2 = simplified[i + 1]

        dx1, dy1 = x1 - x0, y1 - y0
        dx2, dy2 = x2 - x1, y2 - y1
        d1 = abs(dx1) + abs(dy1)
        d2 = abs(dx2) + abs(dy2)
        r = min(corner_r, d1 / 2.0, d2 / 2.0)

        if r < 1.0:
            cmds.append(f"L {x1:.1f} {y1:.1f}")
            continue

        ux1 = 0.0 if d1 == 0 else dx1 / d1
        uy1 = 0.0 if d1 == 0 else dy1 / d1
        ux2 = 0.0 if d2 == 0 else dx2 / d2
        uy2 = 0.0 if d2 == 0 else dy2 / d2

        bx, by = x1 - ux1 * r, y1 - uy1 * r
        ax, ay = x1 + ux2 * r, y1 + uy2 * r
        cmds.append(f"L {bx:.1f} {by:.1f} Q {x1:.1f} {y1:.1f} {ax:.1f} {ay:.1f}")

    xn, yn = simplified[-1]
    cmds.append(f"L {xn:.1f} {yn:.1f}")
    return " ".join(cmds)


def route_graph(layout: GraphLayout) -> RoutedGraph:
    """
    Calcule les pistes horizontales et verticales, place le bloc Sink en cascade,
    détermine les abscisses X des colonnes et normalise les ordonnées Y.
    """
    cols = layout.cols
    edges = layout.edges
    sink_node = layout.sink_node
    num_cols = len(layout.col_specs)

    main_nodes = [n for col_nodes in cols for n in col_nodes]
    main_min_y = min((n.y for n in main_nodes), default=0.0)
    main_max_y = max((n.y + n.h for n in main_nodes), default=0.0)

    h_tracks: list[tuple[int, int, float]] = []
    gap_segs: dict[int, list[VSeg]] = {g: [] for g in range(-1, num_cols)}

    # 8A. Longues arêtes et boucles principales
    non_adj = [e for e in edges if (e.is_long or e.is_backward) and not e.is_sink]
    non_adj.sort(key=lambda e: (abs(e.dst.col - e.src.col), min(e.y_src, e.y_dst)))

    for e in non_adj:
        pref_y = (e.y_src + e.y_dst) / 2.0
        if e.is_long:
            e.y_bus = find_horizontal_track(
                span_lo=e.src.col + 1,
                span_hi=e.dst.col - 1,
                pref_y=pref_y,
                allow_middle=True,
                cols=cols,
                h_tracks=h_tracks,
                global_min_y=main_min_y,
                global_max_y=main_max_y,
            )
            e.gap_left = e.src.col
            e.gap_right = e.dst.col - 1
            if abs(e.y_src - e.y_bus) >= 0.5:
                gap_segs[e.gap_left].append(VSeg(e, "left", e.y_src, e.y_bus))
            if abs(e.y_bus - e.y_dst) >= 0.5:
                gap_segs[e.gap_right].append(VSeg(e, "right", e.y_bus, e.y_dst))
        else:
            e.y_bus = find_horizontal_track(
                span_lo=e.dst.col,
                span_hi=e.src.col,
                pref_y=pref_y,
                allow_middle=False,
                cols=cols,
                h_tracks=h_tracks,
                global_min_y=main_min_y,
                global_max_y=main_max_y,
            )
            e.gap_left = e.src.col
            e.gap_right = e.dst.col - 1
            gap_segs[e.gap_left].append(VSeg(e, "left", e.y_src, e.y_bus))
            gap_segs[e.gap_right].append(VSeg(e, "right", e.y_bus, e.y_dst))

    # 8B. Arêtes adjacentes principales
    for e in edges:
        if not e.is_long and not e.is_backward and not e.is_sink:
            e.gap_left = e.src.col
            if abs(e.y_src - e.y_dst) >= 0.5:
                gap_segs[e.gap_left].append(VSeg(e, "left", e.y_src, e.y_dst))

    # 8C. Placement du bloc Sink strictement sous tout le graphe principal + cascade sans croisement
    if sink_node is not None:
        bottom_of_main = max([main_max_y] + [ty for (_, _, ty) in h_tracks])
        sink_node.y = bottom_of_main + SINK_GAP_Y

        # Tri (-src.col, y_src) : emboîtement en L sans croisement entre lignes de surplus
        sink_node.in_edges.sort(key=lambda e: (-e.src.col, e.y_src, e.edge_idx))
        ni = len(sink_node.in_edges)
        for idx, e in enumerate(sink_node.in_edges):
            e.y_dst = sink_node.cy + (idx - (ni - 1) / 2.0) * PORT_PITCH
            e.y_bus = e.y_dst
            e.gap_left = e.src.col
            gap_segs[e.gap_left].append(VSeg(e, "left", e.y_src, e.y_dst))

    # Attribution des pistes verticales sans chevauchement
    gap_lane_counts: dict[int, int] = {g: assign_vertical_lanes(segs) for g, segs in gap_segs.items()}

    # 9. Calcul des abscisses X
    left_label_w = [0.0] * num_cols
    right_label_w = [0.0] * num_cols

    for e in edges:
        pw = e.pill_w
        left_label_w[e.src.col] = max(left_label_w[e.src.col], pw + 24.0)
        if e.is_long or e.is_backward or e.is_sink:
            right_label_w[e.dst.col] = max(right_label_w[e.dst.col], pw + 24.0)

    left_gutter_lanes = gap_lane_counts.get(-1, 0)
    left_gutter_w = (
        (left_gutter_lanes * V_LANE_SPACING + 24.0 + max(24.0, right_label_w[0]))
        if left_gutter_lanes > 0
        else 0.0
    )

    col_x: list[float] = [0.0] * num_cols
    gap_lanes_x0: dict[int, float] = {}

    if left_gutter_lanes > 0:
        gap_lanes_x0[-1] = MARGIN_X + 8.0

    cur_x = MARGIN_X + left_gutter_w
    for c in range(num_cols):
        col_x[c] = cur_x
        if c < num_cols - 1:
            l_zone = max(28.0, left_label_w[c])
            n_lanes = gap_lane_counts.get(c, 0)
            v_zone = max(22.0, n_lanes * V_LANE_SPACING + 16.0)
            r_zone = max(28.0, right_label_w[c + 1])
            gap_lanes_x0[c] = cur_x + NODE_W + l_zone + 8.0
            cur_x += NODE_W + l_zone + v_zone + r_zone

    right_gutter_lanes = gap_lane_counts.get(num_cols - 1, 0)
    if right_gutter_lanes > 0:
        gap_lanes_x0[num_cols - 1] = cur_x + NODE_W + max(28.0, left_label_w[num_cols - 1]) + 8.0
        right_gutter_w = (
            max(28.0, left_label_w[num_cols - 1]) + right_gutter_lanes * V_LANE_SPACING + 24.0
        )
    else:
        right_gutter_w = 0.0

    total_w = cur_x + NODE_W + right_gutter_w + MARGIN_X

    for c, col_nodes in enumerate(cols):
        for n in col_nodes:
            n.x = col_x[c]
    if sink_node is not None:
        sink_node.x = col_x[sink_node.col]

    # 10. Normalisation verticale globale
    all_nodes = main_nodes + ([sink_node] if sink_node is not None else [])
    all_ys = [n.y for n in all_nodes] + [n.y + n.h for n in all_nodes]
    all_ys += [ty for (_, _, ty) in h_tracks]
    min_y = min(all_ys)
    max_y = max(all_ys)

    y_shift = MARGIN_TOP + HEADER_H + 18.0 - min_y
    total_h = max_y + y_shift + MARGIN_BOTTOM

    for n in all_nodes:
        n.y += y_shift
    for e in edges:
        e.y_src += y_shift
        e.y_dst += y_shift
        if e.y_bus is not None:
            e.y_bus += y_shift

    main_bottom_shifted = (main_max_y + y_shift) if main_nodes else (total_h - MARGIN_BOTTOM)

    return RoutedGraph(
        col_specs=layout.col_specs,
        col_x=col_x,
        gap_lanes_x0=gap_lanes_x0,
        all_nodes=all_nodes,
        edges=edges,
        sink_node=sink_node,
        step_idx_to_id=layout.step_idx_to_id,
        total_w=total_w,
        total_h=total_h,
        main_bottom_shifted=main_bottom_shifted,
    )