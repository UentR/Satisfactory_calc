from __future__ import annotations

import hashlib
import html
from dataclasses import dataclass, field
from typing import Callable
from satisfactory_calc.logistics import format_line_badge, is_fluid_item

from satisfactory_calc.core.model import GameData, get_item_unit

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

_PALETTE_FALLBACK = [
    "#38bdf8",
    "#fb923c",
    "#a78bfa",
    "#34d399",
    "#f472b6",
    "#facc15",
    "#60a5fa",
    "#f87171",
    "#2dd4bf",
    "#c084fc",
    "#a3e635",
    "#fbbf24",
]


def _default_fmt_num(val: float, max_dec: int = 2) -> str:
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def _fmt_rate(val: float, fmt: Callable[[float, int], str]) -> str:
    if 0.0 < val < 0.0001:
        return "<0.0001"
    return fmt(val, 4 if val < 1.0 else 2)


def _item_color(item_name: str) -> str:
    low = item_name.lower()
    if "water" in low:
        return "#38bdf8"
    if "heavy oil" in low or "polymer" in low:
        return "#c084fc"
    if "crude oil" in low:
        return "#a855f7"
    if "fuel" in low or "turbofuel" in low or "rocket" in low:
        return "#fb923c"
    if "rubber" in low or "plastic" in low:
        return "#3b82f6"
    if "copper" in low or "wire" in low or "cable" in low:
        return "#d97757"
    if "caterium" in low or "quickwire" in low:
        return "#facc15"
    if "aluminum" in low or "alumina" in low or "bauxite" in low or "silica" in low or "quartz" in low:
        return "#60a5fa"
    if "uranium" in low or "plutonium" in low or "ficsonium" in low or "nuclear" in low:
        return "#4ade80"
    if "nitrogen" in low or "nitric" in low:
        return "#e2e8f0"
    if "sulfur" in low or "sulfuric" in low:
        return "#fde047"
    if "coal" in low or "steel" in low:
        return "#94a3b8"
    if "iron" in low or "screw" in low or "rod" in low or "plate" in low:
        return "#cbd5e1"
    if "concrete" in low or "limestone" in low:
        return "#d6d3d1"
    digest = int(hashlib.md5(low.encode("utf-8")).hexdigest()[:8], 16)
    return _PALETTE_FALLBACK[digest % len(_PALETTE_FALLBACK)]


def _wrap_text(text: str, max_chars: int, max_lines: int = 2) -> list[str]:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    cur = words[0]
    for w in words[1:]:
        if len(cur) + 1 + len(w) <= max_chars:
            cur = f"{cur} {w}"
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
    if len(lines) < max_lines:
        lines.append(cur)
    else:
        lines[-1] = lines[-1][: max(1, max_chars - 1)].rstrip() + "…"

    out: list[str] = []
    for ln in lines[:max_lines]:
        if len(ln) > max_chars:
            out.append(ln[: max(1, max_chars - 1)].rstrip() + "…")
        else:
            out.append(ln)
    return out


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    return text[: max(1, max_chars - 1)].rstrip() + "…"


def _est_pill_width(item_label: str, rate_label: str) -> float:
    return (len(item_label) + len(rate_label) + 2) * 6.0 + 18.0


@dataclass
class _Node:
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
    in_edges: list["_Edge"] = field(default_factory=list)
    out_edges: list["_Edge"] = field(default_factory=list)

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0


@dataclass
class _Edge:
    edge_idx: int
    src: _Node
    dst: _Node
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
    line_tooltip: str = ""

    @property
    def pill_item(self) -> str:
        return _truncate(self.item_name, 20)

    @property
    def pill_w(self) -> float:
        return _est_pill_width(self.pill_item, self.rate_str)


@dataclass
class _VSeg:
    edge: _Edge
    side: str  # "left" | "right"
    y1: float
    y2: float

    @property
    def y_min(self) -> float:
        return min(self.y1, self.y2)

    @property
    def y_max(self) -> float:
        return max(self.y1, self.y2)


def _assign_vertical_lanes(segs: list[_VSeg]) -> int:
    """Assigne des pistes verticales sans chevauchement (garde minimale V_LANE_CLEARANCE)."""
    if not segs:
        return 0

    def _sort_key(s: _VSeg) -> tuple[int, float, float]:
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


def _find_horizontal_track(
    span_lo: int,
    span_hi: int,
    pref_y: float,
    allow_middle: bool,
    cols: list[list[_Node]],
    h_tracks: list[tuple[int, int, float]],
    global_min_y: float,
    global_max_y: float,
) -> float:
    """Trouve une ordonnée y libre pour un segment horizontal sans traverser de carte."""
    used_ys = [
        ty for (a, b, ty) in h_tracks if not (span_hi < a or span_lo > b)
    ]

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


def _build_orthogonal_path(pts: list[tuple[float, float]], corner_r: float = CORNER_R) -> str:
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


def _render_pill(
    x_left: float,
    y_center: float,
    item_text: str,
    rate_text: str,
    border_color: str,
    full_title: str,
    muted: bool = False,
) -> str:
    w = _est_pill_width(item_text, rate_text)
    y_top = y_center - PILL_H / 2.0
    esc_item = html.escape(item_text)
    esc_rate = html.escape(rate_text)
    esc_title = html.escape(full_title)
    bg = "#17191e" if muted else "#1c2026"
    stroke_op = "0.35" if muted else "0.55"
    c_item = "#94a3b8" if muted else "#cbd5e1"
    c_rate = "#cbd5e1" if muted else "#ffffff"
    return (
        f'<g class="edge-pill">'
        f"<title>{esc_title}</title>"
        f'<rect x="{x_left:.1f}" y="{y_top:.1f}" width="{w:.1f}" height="{PILL_H:.1f}" rx="4" '
        f'fill="{bg}" stroke="{border_color}" stroke-opacity="{stroke_op}" stroke-width="1"/>'
        f'<text x="{x_left + 7:.1f}" y="{y_center + 3.5:.1f}" font-size="10.5" '
        f'font-family="Inter, Segoe UI, Roboto, Arial, sans-serif">'
        f'<tspan fill="{c_item}">{esc_item} </tspan>'
        f'<tspan fill="{c_rate}" font-weight="700">{esc_rate}</tspan>'
        f"</text>"
        f"</g>"
    )


def generate_svg_graph(
    plan: dict,
    view: dict,
    data: GameData,
    fmt_num: Callable[[float, int], str] | None = None,
    sink_surplus_threshold: float = 1.0,
    belt_tier: str = "mk5",
    pipe_tier: str = "mk2",
) -> tuple[str, dict[int, str]]:
    """
    Génère un graphe SVG par colonnes (Entrées -> Étape 1 -> Étape 2 -> ... -> Sorties)
    avec routage orthogonal strict sans chevauchement.

    Les petits surplus non ciblés (<= sink_surplus_threshold /min) ne créent pas de sortie
    dans la colonne SORTIES : leurs flux descendent directement vers un bloc AWESOME Sink
    discret placé en bas du graphe.
    """
    fmt = fmt_num or _default_fmt_num
    done_set: set[str] = view["valid_done"]
    desired: set[str] = set(plan.get("desired_items", set()))
    total_sink_pts = float(plan.get("summary", {}).get("sink_points_per_min", 0.0) or 0.0)

    def _is_minor_surplus(item_id: str, qty: float) -> bool:
        if sink_surplus_threshold <= 0.0:
            return False
        if item_id in desired:
            return False
        if qty > sink_surplus_threshold + 1e-9:
            return False
        # En mode Sink Points (desired vide), ne masque jamais un produit final qui pèse >= 1 % du score
        if not desired and total_sink_pts > 0.0:
            item_pts = float(data.items.get(item_id, {}).get("sinkPoints", 0.0) or 0.0) * qty
            if item_pts >= 0.01 * total_sink_pts:
                return False
        return True

    regular_outputs: dict[str, float] = {}
    sink_outputs: dict[str, float] = {}
    for item_id, qty in view["visible_outputs"].items():
        if _is_minor_surplus(item_id, float(qty)):
            sink_outputs[item_id] = float(qty)
        else:
            regular_outputs[item_id] = float(qty)

    # 1. Colonnes actives
    has_inputs = bool(view["visible_inputs"])
    step_depths = sorted({int(s["depth"]) for s in view["visible_steps"]})
    has_regular_outputs = bool(regular_outputs)
    has_sink = bool(sink_outputs)

    # (id_key, label, accent_color, draw_band)
    col_specs: list[tuple[str, str, str, bool]] = []
    col_key_to_idx: dict[str, int] = {}

    if has_inputs:
        col_key_to_idx["IN"] = len(col_specs)
        col_specs.append(("IN", "ENTRÉES", "#ef4444", True))
    for d in step_depths:
        ck = f"D_{d}"
        col_key_to_idx[ck] = len(col_specs)
        col_specs.append((ck, f"ÉTAPE {d + 1}", "#fa9549", True))
    if has_regular_outputs:
        col_key_to_idx["OUT"] = len(col_specs)
        col_specs.append(("OUT", "SORTIES", "#f59e0b", True))
    elif has_sink:
        # Colonne fantôme uniquement pour aligner le bloc Sink à droite des étapes
        col_key_to_idx["SINK_COL"] = len(col_specs)
        col_specs.append(("SINK_COL", "", "#64748b", False))

    if not col_specs:
        empty_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 120" width="420" height="120">'
            '<text x="210" y="65" text-anchor="middle" fill="#9ca3af" font-size="14" '
            'font-family="Inter, Segoe UI, sans-serif">Aucun bloc visible dans le graphe.</text>'
            "</svg>"
        )
        return empty_svg, {}

    num_cols = len(col_specs)
    cols: list[list[_Node]] = [[] for _ in range(num_cols)]
    node_by_key: dict[str, _Node] = {}
    step_idx_to_id: dict[int, str] = {}
    node_counter = 0
    step_counter = 0
    misc_counter = 0

    # 2. Créer les nœuds principaux
    # 2A. Entrées
    for item_id, qty in sorted(
        view["visible_inputs"].items(),
        key=lambda kv: data.items.get(kv[0], {}).get("name", kv[0]).lower(),
    ):
        misc_counter += 1
        node_counter += 1
        name = data.items.get(item_id, {}).get("name", item_id)
        unit = get_item_unit(data, item_id)
        n = _Node(
            key=f"IN::{item_id}",
            node_idx=node_counter,
            dom_id=f"IO_{misc_counter}",
            col=col_key_to_idx["IN"],
            kind="input",
            clickable=False,
            fill="#222428",
            stroke="#e53935",
            tag_text="ENTRÉE",
            tag_color="#f87171",
            title_lines=_wrap_text(name, 22, 2),
            sub_lines=[f"{_fmt_rate(float(qty), fmt)} {unit}"],
            sort_group=0,
            sort_name=name.lower(),
        )
        cols[n.col].append(n)
        node_by_key[n.key] = n

    # 2B. Étapes visibles (cliquables)
    for step in view["visible_steps"]:
        step_counter += 1
        node_counter += 1
        step_id = step["id"]
        step_idx_to_id[step_counter] = step_id
        m_name = step["machine_name"]
        r_name = step["name"]
        col_idx = col_key_to_idx[f"D_{int(step['depth'])}"]
        cycle_badge = " ⟳" if step.get("in_cycle") else ""

        if step_id in done_set:
            if step["kind"] == "generator":
                title_lines = [f"✓ Fait : +{step['power_mw']:.1f} MW"]
                sub_lines = _wrap_text(m_name, 24, 1)
            else:
                title_lines = ["✓ Fait"]
                sub_lines = []
                for item_id, qty in list(step["raw_out"].items())[:2]:
                    iname = data.items.get(item_id, {}).get("name", item_id)
                    u = get_item_unit(data, item_id)
                    sub_lines.append(_truncate(f"{_fmt_rate(float(qty), fmt)} {u} {iname}", 25))
                if not sub_lines:
                    sub_lines = _wrap_text(r_name, 24, 1)
            n = _Node(
                key=f"ACT::{step_id}",
                node_idx=node_counter,
                dom_id=f"STEP_{step_counter}",
                col=col_idx,
                kind="step",
                clickable=True,
                fill="#162b1d",
                stroke="#66bb6a",
                title_lines=title_lines,
                sub_lines=sub_lines,
                extra_text="(clic pour déplier)",
                extra_color="#86efac",
                sort_group=0,
                sort_name=r_name.lower(),
            )
        elif step["kind"] == "generator":
            n = _Node(
                key=f"ACT::{step_id}",
                node_idx=node_counter,
                dom_id=f"STEP_{step_counter}",
                col=col_idx,
                kind="step",
                clickable=True,
                fill="#1b2922",
                stroke="#43a047",
                title_lines=_wrap_text(f"x{fmt(step['machines'], 4)} {m_name}", 23, 2),
                sub_lines=_wrap_text(f"({r_name}){cycle_badge}", 25, 2),
                extra_text=f"+{step['power_mw']:.1f} MW",
                extra_color="#4ade80",
                sort_group=1,
                sort_name=r_name.lower(),
            )
        else:
            low = m_name.lower()
            if "smelter" in low or "foundry" in low:
                fill, stroke = "#26251c", "#eab308"
            elif "refinery" in low or "blender" in low or "packager" in low:
                fill, stroke = "#241e29", "#ab47bc"
            else:
                fill, stroke = "#24211e", "#fb8c00"
            n = _Node(
                key=f"ACT::{step_id}",
                node_idx=node_counter,
                dom_id=f"STEP_{step_counter}",
                col=col_idx,
                kind="step",
                clickable=True,
                fill=fill,
                stroke=stroke,
                title_lines=_wrap_text(f"x{fmt(step['machines'], 4)} {m_name}", 23, 2),
                sub_lines=_wrap_text(f"({r_name}){cycle_badge}", 25, 2),
                sort_group=0,
                sort_name=r_name.lower(),
            )

        cols[n.col].append(n)
        node_by_key[n.key] = n

    # 2C. Sorties principales & sous-produits significatifs
    for item_id, qty in sorted(
        regular_outputs.items(),
        key=lambda kv: (
            0 if ((not desired) or (kv[0] in desired)) else 1,
            data.items.get(kv[0], {}).get("name", kv[0]).lower(),
        ),
    ):
        misc_counter += 1
        node_counter += 1
        name = data.items.get(item_id, {}).get("name", item_id)
        unit = get_item_unit(data, item_id)
        is_main = (not desired) or (item_id in desired)
        suffix = "" if is_main else "*"
        n = _Node(
            key=f"OUT::{item_id}",
            node_idx=node_counter,
            dom_id=f"IO_{misc_counter}",
            col=col_key_to_idx["OUT"],
            kind="output" if is_main else "byproduct",
            clickable=False,
            fill="#2b231b" if is_main else "#251f29",
            stroke="#ff9800" if is_main else "#ce93d8",
            stroke_dash="" if is_main else "5 4",
            tag_text="SORTIE" if is_main else "SOUS-PRODUIT",
            tag_color="#fbbf24" if is_main else "#d8b4fe",
            title_lines=[f"{_fmt_rate(qty, fmt)} {unit}"],
            sub_lines=_wrap_text(f"{name}{suffix}", 24, 2),
            sort_group=0 if is_main else 1,
            sort_name=name.lower(),
        )
        cols[n.col].append(n)
        node_by_key[n.key] = n

    # 2D. Bloc AWESOME Sink unique en bas du graphe (hors des colonnes principales)
    sink_node: _Node | None = None
    if has_sink:
        misc_counter += 1
        node_counter += 1
        sink_col = col_key_to_idx["OUT"] if has_regular_outputs else col_key_to_idx["SINK_COL"]
        n_items = len(sink_outputs)
        sink_node = _Node(
            key="SINK::SURPLUS",
            node_idx=node_counter,
            dom_id=f"IO_{misc_counter}",
            col=sink_col,
            kind="sink",
            clickable=False,
            fill="#1b1e24",
            stroke="#64748b",
            stroke_dash="6 4",
            tag_text="TROP-PLEIN",
            tag_color="#94a3b8",
            title_lines=["AWESOME Sink"],
            sub_lines=[f"{n_items} surplus négligeable{'s' if n_items > 1 else ''}"],
            extra_text=f"(≤ {fmt(sink_surplus_threshold, 2)} /min)",
            extra_color="#64748b",
        )

    # 3. Créer les arêtes visibles (les petits surplus pointent directement vers sink_node)
    edges: list[_Edge] = []
    for idx, e in enumerate(view["visible_edges"], start=1):
        src = node_by_key.get(e["from"])
        to_key = e["to"]
        is_sink_edge = False
        if to_key.startswith("OUT::") and to_key.removeprefix("OUT::") in sink_outputs and sink_node is not None:
            dst = sink_node
            is_sink_edge = True
        else:
            dst = node_by_key.get(to_key)

        if not src or not dst:
            continue

        item_name = e["item_name"]
        rate_val = float(e["rate"])
        unit_str = str(e.get("unit", "/min"))
        fluid = is_fluid_item(data, e.get("item"), unit_str)
        line_badge, line_tip, _ = format_line_badge(rate_val, fluid, belt_tier, pipe_tier)
        base_rate = f"{_fmt_rate(rate_val, fmt)} {unit_str}"
        rate_str = f"{base_rate} • {line_badge}" if (line_badge and not is_sink_edge) else base_rate
        edge = _Edge(
            edge_idx=idx,
            src=src,
            dst=dst,
            item_name=item_name,
            rate_str=rate_str,
            color=_item_color(item_name),
            is_long=(not is_sink_edge) and ((dst.col - src.col) > 1),
            is_backward=(not is_sink_edge) and (dst.col <= src.col),
            is_sink=is_sink_edge,
            line_tooltip=line_tip,
        )
        edges.append(edge)
        src.out_edges.append(edge)
        dst.in_edges.append(edge)

    if sink_node is not None and not sink_node.in_edges:
        sink_node = None

    # 4. Réduction des croisements par heuristique barycentrique (uniquement sur les nœuds principaux)
    for c in range(num_cols):
        cols[c].sort(key=lambda n: (n.sort_group, n.sort_name))

    rank: dict[int, float] = {}

    def _refresh_ranks() -> None:
        for col_nodes in cols:
            for r_i, nd in enumerate(col_nodes):
                rank[nd.node_idx] = float(r_i)

    _refresh_ranks()
    for _ in range(4):
        for c in range(1, num_cols):
            def _bary_left(nd: _Node) -> tuple[int, float, float]:
                preds = [rank[e.src.node_idx] for e in nd.in_edges if not e.is_sink and e.src.col < c]
                b = sum(preds) / len(preds) if preds else rank[nd.node_idx]
                grp = nd.sort_group if nd.kind in {"output", "byproduct"} else 0
                return (grp, b, rank[nd.node_idx])

            cols[c].sort(key=_bary_left)
            _refresh_ranks()

        for c in range(num_cols - 2, -1, -1):
            def _bary_right(nd: _Node) -> tuple[int, float, float]:
                succs = [rank[e.dst.node_idx] for e in nd.out_edges if not e.is_sink and e.dst.col > c]
                b = sum(succs) / len(succs) if succs else rank[nd.node_idx]
                grp = nd.sort_group if nd.kind in {"output", "byproduct"} else 0
                return (grp, b, rank[nd.node_idx])

            cols[c].sort(key=_bary_right)
            _refresh_ranks()

    # 5. Hauteur de chaque carte (principales + Sink)
    def _compute_node_height(n: _Node) -> float:
        text_h = 20.0
        if n.tag_text:
            text_h += 14.0
        text_h += len(n.title_lines) * 16.0
        text_h += len(n.sub_lines) * 14.5
        if n.extra_text:
            text_h += 16.0
        max_ports = max(len(n.in_edges), len(n.out_edges), 1)
        ports_h = max_ports * PORT_PITCH + 20.0
        return max(NODE_MIN_H, text_h, ports_h)

    for col_nodes in cols:
        for n in col_nodes:
            n.h = _compute_node_height(n)
    if sink_node is not None:
        sink_node.h = _compute_node_height(sink_node)

    # 6. Placement vertical Y des cartes principales
    for c in range(num_cols):
        y_cursor = 0.0
        for n in cols[c]:
            if c > 0:
                pred_ys = [e.src.cy for e in n.in_edges if not e.is_sink and e.src.col < c]
                if pred_ys:
                    desired_y = (sum(pred_ys) / len(pred_ys)) - n.h / 2.0
                    y_cursor = max(y_cursor, desired_y)
            n.y = y_cursor
            y_cursor = n.y + n.h + NODE_GAP_Y

    if num_cols > 1 and cols[0]:
        y_cursor = 0.0
        for n in cols[0]:
            succ_ys = [e.dst.cy for e in n.out_edges if not e.is_sink and e.dst.col > 0]
            if succ_ys:
                desired_y = (sum(succ_ys) / len(succ_ys)) - n.h / 2.0
                y_cursor = max(y_cursor, desired_y)
            n.y = y_cursor
            y_cursor = n.y + n.h + NODE_GAP_Y

    # 7. Ports Y des nœuds principaux (les sorties vers Sink sont regroupées tout en bas du bord droit)
    def _assign_main_ports() -> None:
        for col_nodes in cols:
            for n in col_nodes:
                n.out_edges.sort(key=lambda e: (1 if e.is_sink else 0, e.dst.cy, e.dst.col, e.edge_idx))
                n.in_edges.sort(key=lambda e: (e.src.cy, -e.src.col, e.edge_idx))

                no = len(n.out_edges)
                for idx, e in enumerate(n.out_edges):
                    e.y_src = n.cy + (idx - (no - 1) / 2.0) * PORT_PITCH

                ni = len(n.in_edges)
                for idx, e in enumerate(n.in_edges):
                    e.y_dst = n.cy + (idx - (ni - 1) / 2.0) * PORT_PITCH

    _assign_main_ports()

    # Anti-collision de moignons horizontaux entre colonnes adjacentes
    for c in range(1, num_cols):
        left_out_ports = [
            (e.y_src, e.edge_idx) for nd in cols[c - 1] for e in nd.out_edges
        ]
        for i, nd in enumerate(cols[c]):
            for _ in range(3):
                conflict = False
                for e in nd.in_edges:
                    if e.src.col == c - 1:
                        for oy, o_idx in left_out_ports:
                            if o_idx != e.edge_idx and abs(e.y_dst - oy) < 7.0:
                                conflict = True
                                break
                    if conflict:
                        break
                if not conflict:
                    break
                nd.y += 10.0
                for j in range(i + 1, len(cols[c])):
                    min_y_j = cols[c][j - 1].y + cols[c][j - 1].h + NODE_GAP_Y
                    if cols[c][j].y < min_y_j:
                        cols[c][j].y = min_y_j
                _assign_main_ports()

    # 8. Routage logique : arêtes principales d'abord, puis placement du Sink en bas et routage en cascade
    main_nodes = [n for col_nodes in cols for n in col_nodes]
    main_min_y = min((n.y for n in main_nodes), default=0.0)
    main_max_y = max((n.y + n.h for n in main_nodes), default=0.0)

    h_tracks: list[tuple[int, int, float]] = []
    gap_segs: dict[int, list[_VSeg]] = {g: [] for g in range(-1, num_cols)}

    # 8A. Longues arêtes et boucles principales
    non_adj = [e for e in edges if (e.is_long or e.is_backward) and not e.is_sink]
    non_adj.sort(key=lambda e: (abs(e.dst.col - e.src.col), min(e.y_src, e.y_dst)))

    for e in non_adj:
        pref_y = (e.y_src + e.y_dst) / 2.0
        if e.is_long:
            e.y_bus = _find_horizontal_track(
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
                gap_segs[e.gap_left].append(_VSeg(e, "left", e.y_src, e.y_bus))
            if abs(e.y_bus - e.y_dst) >= 0.5:
                gap_segs[e.gap_right].append(_VSeg(e, "right", e.y_bus, e.y_dst))
        else:
            e.y_bus = _find_horizontal_track(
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
            gap_segs[e.gap_left].append(_VSeg(e, "left", e.y_src, e.y_bus))
            gap_segs[e.gap_right].append(_VSeg(e, "right", e.y_bus, e.y_dst))

    # 8B. Arêtes adjacentes principales
    for e in edges:
        if not e.is_long and not e.is_backward and not e.is_sink:
            e.gap_left = e.src.col
            if abs(e.y_src - e.y_dst) >= 0.5:
                gap_segs[e.gap_left].append(_VSeg(e, "left", e.y_src, e.y_dst))

    # 8C. Placement du bloc Sink strictement sous tout le graphe principal + cascade sans croisement
    if sink_node is not None:
        bottom_of_main = max([main_max_y] + [ty for (_, _, ty) in h_tracks])
        sink_node.y = bottom_of_main + SINK_GAP_Y

        # Tri (-src.col, y_src) : les sources les plus à droite arrivent en haut du Sink,
        # les plus à gauche en bas -> emboîtement en L sans aucun croisement entre lignes de surplus.
        sink_node.in_edges.sort(key=lambda e: (-e.src.col, e.y_src, e.edge_idx))
        ni = len(sink_node.in_edges)
        for idx, e in enumerate(sink_node.in_edges):
            e.y_dst = sink_node.cy + (idx - (ni - 1) / 2.0) * PORT_PITCH
            e.y_bus = e.y_dst
            e.gap_left = e.src.col
            gap_segs[e.gap_left].append(_VSeg(e, "left", e.y_src, e.y_dst))

    # Attribution des pistes verticales sans chevauchement
    gap_lane_counts: dict[int, int] = {}
    for g, segs in gap_segs.items():
        gap_lane_counts[g] = _assign_vertical_lanes(segs)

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

    def _lane_x(gap_idx: int, lane_idx: int) -> float:
        return gap_lanes_x0[gap_idx] + lane_idx * V_LANE_SPACING

    # 11. Construction du SVG
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total_w:.1f} {total_h:.1f}" '
        f'width="{total_w:.1f}" height="{total_h:.1f}" class="sat-svg-graph">'
    ]

    # 11A. Colonnes d'étapes (uniquement sur la zone principale, au-dessus du Sink)
    parts.append('<g class="stage-columns">')
    col_band_y = MARGIN_TOP + HEADER_H + 4.0
    col_band_h = max(40.0, main_bottom_shifted - col_band_y + 16.0)
    for c, (_, title, accent, draw_band) in enumerate(col_specs):
        if not draw_band:
            continue
        bx = col_x[c] - 12.0
        bw = NODE_W + 24.0
        parts.append(
            f'<rect x="{bx:.1f}" y="{col_band_y:.1f}" width="{bw:.1f}" height="{col_band_h:.1f}" '
            f'rx="12" fill="rgba(255,255,255,0.02)" stroke="rgba(255,255,255,0.05)" stroke-width="1"/>'
        )
        hy = MARGIN_TOP
        parts.append(
            f'<rect x="{bx:.1f}" y="{hy:.1f}" width="{bw:.1f}" height="{HEADER_H - 10:.1f}" '
            f'rx="8" fill="#23262d" stroke="{accent}" stroke-opacity="0.65" stroke-width="1.5"/>'
        )
        parts.append(
            f'<text x="{col_x[c] + NODE_W / 2:.1f}" y="{hy + 20.5:.1f}" text-anchor="middle" '
            f'fill="{accent}" font-size="12" font-weight="700" letter-spacing="0.8" '
            f'font-family="Inter, Segoe UI, Roboto, Arial, sans-serif">{html.escape(title)}</text>'
        )

    # Séparateur discret pour la zone Sink en bas
    if sink_node is not None:
        sep_y = sink_node.y - 22.0
        parts.append(
            f'<line x1="{MARGIN_X:.1f}" y1="{sep_y:.1f}" x2="{total_w - MARGIN_X:.1f}" y2="{sep_y:.1f}" '
            f'stroke="#475569" stroke-opacity="0.38" stroke-width="1" stroke-dasharray="6 6"/>'
        )
        parts.append(
            f'<text x="{MARGIN_X + 4:.1f}" y="{sep_y - 6:.1f}" fill="#64748b" font-size="10" '
            f'font-weight="700" letter-spacing="0.9" font-family="Inter, Segoe UI, Roboto, Arial, sans-serif">'
            f"SURPLUS NÉGLIGEABLES → AWESOME SINK</text>"
        )
    parts.append("</g>")

    # 11B. Arêtes (les lignes Sink sont dessinées en premier pour rester en arrière-plan)
    ordered_edges = [e for e in edges if e.is_sink] + [e for e in edges if not e.is_sink]
    parts.append('<g class="edges-layer">')
    for e in ordered_edges:
        x_start = e.src.x + e.src.w
        x_end = e.dst.x
        x_tip = x_end - 6.0

        pts: list[tuple[float, float]] = [(x_start, e.y_src)]

        if e.is_sink:
            if e.lane_left is not None:
                xv = _lane_x(e.gap_left, e.lane_left)
                pts.append((xv, e.y_src))
                pts.append((xv, e.y_dst))
            pts.append((x_tip, e.y_dst))
        elif not e.is_long and not e.is_backward:
            if e.lane_left is not None:
                xv = _lane_x(e.gap_left, e.lane_left)
                pts.append((xv, e.y_src))
                pts.append((xv, e.y_dst))
            pts.append((x_tip, e.y_dst))
        else:
            assert e.y_bus is not None and e.gap_right is not None
            if e.lane_left is not None:
                xv1 = _lane_x(e.gap_left, e.lane_left)
                pts.append((xv1, e.y_src))
                pts.append((xv1, e.y_bus))
            if e.lane_right is not None:
                xv2 = _lane_x(e.gap_right, e.lane_right)
                pts.append((xv2, e.y_bus))
                pts.append((xv2, e.y_dst))
            pts.append((x_tip, e.y_dst))

        d_attr = _build_orthogonal_path(pts)
        if e.is_sink:
            dash_attr = ' stroke-dasharray="4 4"'
            stroke_w = "1.6"
            halo_w = "4.0"
            edge_cls = "edge-group sink-edge"
            full_title = f"Surplus → Sink • {e.item_name} : {e.rate_str}"
        elif e.is_backward:
            dash_attr = ' stroke-dasharray="6 4"'
            stroke_w = "2.2"
            halo_w = "5.2"
            edge_cls = "edge-group"
            full_title = f"{e.item_name} : {e.rate_str} ({e.line_tooltip})"
        else:
            dash_attr = ""
            stroke_w = "2.2"
            halo_w = "5.2"
            edge_cls = "edge-group"
            full_title = f"{e.item_name} : {e.rate_str} ({e.line_tooltip})"

        parts.append(
            f'<g class="{edge_cls}" data-src="{e.src.node_idx}" data-dst="{e.dst.node_idx}">'
            f"<title>{html.escape(full_title)}</title>"
        )
        parts.append(
            f'<path d="{d_attr}" fill="none" stroke="transparent" stroke-width="12"/>'
        )
        parts.append(
            f'<path d="{d_attr}" fill="none" stroke="#181a1f" stroke-width="{halo_w}" '
            f'stroke-linecap="round" stroke-linejoin="round"/>'
        )
        parts.append(
            f'<path class="edge-line" d="{d_attr}" fill="none" stroke="{e.color}" '
            f'stroke-width="{stroke_w}" stroke-linecap="round" stroke-linejoin="round"{dash_attr}/>'
        )
        parts.append(
            f'<polygon points="{x_end - 9:.1f},{e.y_dst - 4.0:.1f} '
            f'{x_end - 1:.1f},{e.y_dst:.1f} '
            f'{x_end - 9:.1f},{e.y_dst + 4.0:.1f}" fill="{e.color}"/>'
        )
        parts.append(
            _render_pill(
                x_left=x_start + 10.0,
                y_center=e.y_src,
                item_text=e.pill_item,
                rate_text=e.rate_str,
                border_color=e.color,
                full_title=full_title,
                muted=e.is_sink,
            )
        )
        if e.is_long or e.is_backward or e.is_sink:
            pw = e.pill_w
            parts.append(
                _render_pill(
                    x_left=x_end - pw - 12.0,
                    y_center=e.y_dst,
                    item_text=e.pill_item,
                    rate_text=e.rate_str,
                    border_color=e.color,
                    full_title=full_title,
                    muted=e.is_sink,
                )
            )
        parts.append("</g>")
    parts.append("</g>")

    # 11C. Cartes (nœuds) + points de connexion
    parts.append('<g class="nodes-layer">')
    for n in all_nodes:
        if n.clickable:
            cls = "node step-node"
        elif n.kind == "sink":
            cls = "node sink-node"
        else:
            cls = "node io-node"
        dash = f' stroke-dasharray="{n.stroke_dash}"' if n.stroke_dash else ""
        parts.append(
            f'<g class="{cls}" id="{n.dom_id}" data-node-key="{n.node_idx}">'
        )
        parts.append(
            f'<rect x="{n.x + 2:.1f}" y="{n.y + 3:.1f}" width="{n.w:.1f}" height="{n.h:.1f}" '
            f'rx="10" fill="rgba(0,0,0,0.35)"/>'
        )
        parts.append(
            f'<rect class="node-box" x="{n.x:.1f}" y="{n.y:.1f}" width="{n.w:.1f}" height="{n.h:.1f}" '
            f'rx="10" fill="{n.fill}" stroke="{n.stroke}" stroke-width="2.2"{dash}/>'
        )

        line_specs: list[tuple[str, float, str, str, str]] = []
        if n.tag_text:
            line_specs.append((n.tag_text, 14.0, "9.5", n.tag_color, "700"))
        for tl in n.title_lines:
            line_specs.append((tl, 16.0, "12.5", "#e2e8f0" if n.kind == "sink" else "#ffffff", "700"))
        for sl in n.sub_lines:
            line_specs.append((sl, 14.5, "11", "#94a3b8" if n.kind == "sink" else "#cbd5e1", "400"))
        if n.extra_text:
            line_specs.append((n.extra_text, 15.0, "10.5", n.extra_color, "600"))

        total_txt_h = sum(sp[1] for sp in line_specs)
        cur_ty = n.cy - total_txt_h / 2.0
        cx = n.x + n.w / 2.0
        for txt, lh, fsize, fcolor, fweight in line_specs:
            cur_ty += lh * 0.78
            parts.append(
                f'<text x="{cx:.1f}" y="{cur_ty:.1f}" text-anchor="middle" '
                f'fill="{fcolor}" font-size="{fsize}" font-weight="{fweight}" '
                f'font-family="Inter, Segoe UI, Roboto, Arial, sans-serif">{html.escape(txt)}</text>'
            )
            cur_ty += lh * 0.22

        for e in n.in_edges:
            parts.append(
                f'<circle cx="{n.x:.1f}" cy="{e.y_dst:.1f}" r="3.4" '
                f'fill="#1c2026" stroke="{e.color}" stroke-width="1.8"/>'
            )
        for e in n.out_edges:
            parts.append(
                f'<circle cx="{n.x + n.w:.1f}" cy="{e.y_src:.1f}" r="3.4" '
                f'fill="#1c2026" stroke="{e.color}" stroke-width="1.8"/>'
            )

        parts.append("</g>")
    parts.append("</g>")

    parts.append("</svg>")
    return "".join(parts), step_idx_to_id