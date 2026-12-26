from __future__ import annotations

import html
from typing import Callable

from satisfactory_calc.core import GameData
from satisfactory_calc.graph.layout import build_layout
from satisfactory_calc.graph.models import (
    HEADER_H,
    MARGIN_TOP,
    MARGIN_X,
    NODE_W,
    PILL_H,
    RoutedGraph,
)
from satisfactory_calc.graph.routing import build_orthogonal_path, route_graph
from satisfactory_calc.graph.styling import default_fmt_num, est_pill_width

_EMPTY_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 420 120" width="420" height="120">'
    '<text x="210" y="65" text-anchor="middle" fill="#9ca3af" font-size="14" '
    'font-family="Inter, Segoe UI, sans-serif">Aucun bloc visible dans le graphe.</text>'
    "</svg>"
)


def _render_pill(
    x_left: float,
    y_center: float,
    item_text: str,
    rate_text: str,
    border_color: str,
    full_title: str,
    muted: bool = False,
) -> str:
    w = est_pill_width(item_text, rate_text)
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


def _render_svg(graph: RoutedGraph) -> str:
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {graph.total_w:.1f} {graph.total_h:.1f}" '
        f'width="{graph.total_w:.1f}" height="{graph.total_h:.1f}" class="sat-svg-graph">'
    ]

    # 1. Colonnes d'étapes (uniquement sur la zone principale, au-dessus du Sink)
    parts.append('<g class="stage-columns">')
    col_band_y = MARGIN_TOP + HEADER_H + 4.0
    col_band_h = max(40.0, graph.main_bottom_shifted - col_band_y + 16.0)
    for c, (_, title, accent, draw_band) in enumerate(graph.col_specs):
        if not draw_band:
            continue
        bx = graph.col_x[c] - 12.0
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
            f'<text x="{graph.col_x[c] + NODE_W / 2:.1f}" y="{hy + 20.5:.1f}" text-anchor="middle" '
            f'fill="{accent}" font-size="12" font-weight="700" letter-spacing="0.8" '
            f'font-family="Inter, Segoe UI, Roboto, Arial, sans-serif">{html.escape(title)}</text>'
        )

    # Séparateur discret pour la zone Sink en bas
    if graph.sink_node is not None:
        sep_y = graph.sink_node.y - 22.0
        parts.append(
            f'<line x1="{MARGIN_X:.1f}" y1="{sep_y:.1f}" x2="{graph.total_w - MARGIN_X:.1f}" y2="{sep_y:.1f}" '
            f'stroke="#475569" stroke-opacity="0.38" stroke-width="1" stroke-dasharray="6 6"/>'
        )
        parts.append(
            f'<text x="{MARGIN_X + 4:.1f}" y="{sep_y - 6:.1f}" fill="#64748b" font-size="10" '
            f'font-weight="700" letter-spacing="0.9" font-family="Inter, Segoe UI, Roboto, Arial, sans-serif">'
            f"SURPLUS NÉGLIGEABLES → AWESOME SINK</text>"
        )
    parts.append("</g>")

    # 2. Arêtes (les lignes Sink sont dessinées en premier pour rester en arrière-plan)
    ordered_edges = [e for e in graph.edges if e.is_sink] + [e for e in graph.edges if not e.is_sink]
    parts.append('<g class="edges-layer">')
    for e in ordered_edges:
        x_start = e.src.x + e.src.w
        x_end = e.dst.x
        x_tip = x_end - 6.0

        pts: list[tuple[float, float]] = [(x_start, e.y_src)]

        if e.is_sink:
            if e.lane_left is not None:
                xv = graph.lane_x(e.gap_left, e.lane_left)
                pts.append((xv, e.y_src))
                pts.append((xv, e.y_dst))
            pts.append((x_tip, e.y_dst))
        elif not e.is_long and not e.is_backward:
            if e.lane_left is not None:
                xv = graph.lane_x(e.gap_left, e.lane_left)
                pts.append((xv, e.y_src))
                pts.append((xv, e.y_dst))
            pts.append((x_tip, e.y_dst))
        else:
            assert e.y_bus is not None and e.gap_right is not None
            if e.lane_left is not None:
                xv1 = graph.lane_x(e.gap_left, e.lane_left)
                pts.append((xv1, e.y_src))
                pts.append((xv1, e.y_bus))
            if e.lane_right is not None:
                xv2 = graph.lane_x(e.gap_right, e.lane_right)
                pts.append((xv2, e.y_bus))
                pts.append((xv2, e.y_dst))
            pts.append((x_tip, e.y_dst))

        d_attr = build_orthogonal_path(pts)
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
            full_title = f"{e.item_name} : {e.rate_str}"
        else:
            dash_attr = ""
            stroke_w = "2.2"
            halo_w = "5.2"
            edge_cls = "edge-group"
            full_title = f"{e.item_name} : {e.rate_str}"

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

    # 3. Cartes (nœuds) + points de connexion
    parts.append('<g class="nodes-layer">')
    for n in graph.all_nodes:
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
    return "".join(parts)


def generate_svg_graph(
    plan: dict,
    view: dict,
    data: GameData,
    fmt_num: Callable[[float, int], str] | None = None,
    sink_surplus_threshold: float = 1.0,
) -> tuple[str, dict[int, str]]:
    """
    Génère un graphe SVG par colonnes (Entrées -> Étape 1 -> Étape 2 -> ... -> Sorties)
    avec routage orthogonal strict sans chevauchement.

    Les petits surplus non ciblés (<= sink_surplus_threshold /min) ne créent pas de sortie
    dans la colonne SORTIES : leurs flux descendent directement vers un bloc AWESOME Sink
    discret placé en bas du graphe.
    """
    fmt = fmt_num or default_fmt_num
    layout = build_layout(
        plan=plan,
        view=view,
        data=data,
        fmt=fmt,
        sink_surplus_threshold=sink_surplus_threshold,
    )
    if not layout.col_specs or (not any(layout.cols) and layout.sink_node is None):
        return _EMPTY_SVG, {}

    routed = route_graph(layout)
    return _render_svg(routed), routed.step_idx_to_id