from __future__ import annotations

import math

from nicegui import app, native, ui
from satisfactory_calc.graph_svg import generate_svg_graph
import multiprocessing

from satisfactory_calc.logistics import BELT_TIERS, PIPE_TIERS, compute_logistics

from satisfactory_calc.core.model import (
    DEFAULT_UNLIMITED_INPUTS,
    MAP_RESOURCES_LIMITS,
    GameData,
    OptimizationResult,
    RecipeFilter,
    build_plan,
    delete_project,
    get_item_unit,
    list_saves,
    load_game_data,
    load_project,
    save_project,
    simplify_plan,
    solve_maximize,
    solve_maximize_rounded,
    solve_target,
)

DATA: GameData = load_game_data()

ITEM_OPTIONS: dict[str, str] = dict(
    sorted(((k, v["name"]) for k, v in DATA.items.items()), key=lambda kv: kv[1].lower())
)
ALT_OPTIONS: dict[str, str] = dict(
    sorted(
        ((k, v["name"]) for k, v in DATA.recipes_alternate.items()),
        key=lambda kv: kv[1].lower(),
    )
)
GEN_OPTIONS: dict[str, str] = {
    k: v["name"]
    for k, v in DATA.generators.items()
    if float(v.get("powerProductionMW", 0) or 0) > 0
}
MACHINE_OPTIONS: dict[str, str] = dict(
    sorted(((k, v["name"]) for k, v in DATA.machines.items()), key=lambda kv: kv[1].lower())
)



PAN_ZOOM_HEAD = """
<style>
  body { background-color: #1f1f1f; color: #ececec; }
  .sat-card { background-color: #2b2b2b; border: 1px solid #3c3c3c; }
  #graph-viewport {
    width: 100%;
    height: 620px;
    overflow: hidden;
    position: relative;
    cursor: grab;
    user-select: none;
    background: radial-gradient(circle, #2a2a2a 1px, #191919 1px);
    background-size: 22px 22px;
  }
  #graph-viewport.dragging { cursor: grabbing; }
  #graph-canvas {
    position: absolute;
    top: 0;
    left: 0;
    transform-origin: 0 0;
    display: inline-block;
  }
  #graph-canvas .node.step-node {
    cursor: pointer;
    transition: opacity 0.12s ease, filter 0.12s ease;
  }
  #graph-canvas .node.step-node:hover .node-box {
    filter: brightness(1.2) drop-shadow(0 0 6px rgba(250, 149, 73, 0.7));
  }
  #graph-canvas .edge-group {
    cursor: pointer;
    transition: opacity 0.12s ease;
  }
  #graph-canvas svg.has-highlight .edge-group { opacity: 0.14; }
  #graph-canvas svg.has-highlight .node { opacity: 0.35; }
  #graph-canvas svg.has-highlight .edge-group.hl { opacity: 1; }
  #graph-canvas svg.has-highlight .edge-group.hl .edge-line { stroke-width: 3.2; }
  #graph-canvas svg.has-highlight .node.hl { opacity: 1; }
  #graph-canvas .edge-group.sink-edge { opacity: 0.48; }
  #graph-canvas svg.has-highlight .edge-group.sink-edge.hl { opacity: 1; }
</style>
<script>
window.SatGraph = (() => {
  const s = {
    scale: 1,
    x: 24,
    y: 24,
    dragging: false,
    moved: false,
    sx: 0,
    sy: 0,
    pendingFit: false,
    observer: null,
  };

  const MIN_SCALE = 0.02;
  const MAX_SCALE = 5.0;

  function els() {
    return {
      vp: document.getElementById('graph-viewport'),
      cv: document.getElementById('graph-canvas'),
      lbl: document.getElementById('graph-zoom-label'),
    };
  }

  function apply() {
    const { cv, lbl } = els();
    if (cv) cv.style.transform = `translate(${s.x}px, ${s.y}px) scale(${s.scale})`;
    if (lbl) lbl.textContent = `${Math.round(s.scale * 100)}%`;
  }

  function normalizeSvg() {
    const { cv } = els();
    if (!cv) return null;
    const svg = cv.querySelector('svg');
    if (!svg) return null;

    let w = 0;
    let h = 0;
    const vb = svg.viewBox?.baseVal;
    if (vb && vb.width > 0 && vb.height > 0) {
      w = vb.width;
      h = vb.height;
    } else if (typeof svg.getBBox === 'function') {
      const box = svg.getBBox();
      w = box.width;
      h = box.height;
    }
    if (w <= 1 || h <= 1) return null;

    if (svg.dataset.normalized !== '1') {
      svg.dataset.normalized = '1';
      svg.removeAttribute('width');
      svg.removeAttribute('height');
      svg.style.width = `${w}px`;
      svg.style.height = `${h}px`;
      svg.style.maxWidth = 'none';
      svg.style.display = 'block';
    }
    return { svg, w, h };
  }

  function clearHighlight(svg) {
    if (!svg) return;
    svg.classList.remove('has-highlight');
    svg.querySelectorAll('.hl').forEach((el) => el.classList.remove('hl'));
  }

  function highlightTarget(target) {
    const { cv } = els();
    const svg = cv?.querySelector('svg');
    if (!svg) return;

    const node = target.closest('.node');
    const edge = target.closest('.edge-group');
    clearHighlight(svg);

    if (node && node.dataset.nodeKey) {
      const k = node.dataset.nodeKey;
      svg.classList.add('has-highlight');
      node.classList.add('hl');
      svg.querySelectorAll('.edge-group').forEach((eg) => {
        if (eg.dataset.src === k || eg.dataset.dst === k) {
          eg.classList.add('hl');
          const otherKey = eg.dataset.src === k ? eg.dataset.dst : eg.dataset.src;
          const otherNode = svg.querySelector(`.node[data-node-key="${otherKey}"]`);
          if (otherNode) otherNode.classList.add('hl');
        }
      });
    } else if (edge) {
      svg.classList.add('has-highlight');
      edge.classList.add('hl');
      const n1 = svg.querySelector(`.node[data-node-key="${edge.dataset.src}"]`);
      const n2 = svg.querySelector(`.node[data-node-key="${edge.dataset.dst}"]`);
      if (n1) n1.classList.add('hl');
      if (n2) n2.classList.add('hl');
    }
  }

  function fit() {
    const { vp } = els();
    const info = normalizeSvg();
    if (!vp || !info || vp.clientWidth <= 0 || vp.clientHeight <= 0) return false;

    const pad = 32;
    const vw = Math.max(100, vp.clientWidth - pad * 2);
    const vh = Math.max(100, vp.clientHeight - pad * 2);

    s.scale = Math.min(1.2, Math.max(MIN_SCALE, Math.min(vw / info.w, vh / info.h)));
    s.x = (vp.clientWidth - info.w * s.scale) / 2;
    s.y = (vp.clientHeight - info.h * s.scale) / 2;
    apply();
    return true;
  }

  function handleMutation() {
    const info = normalizeSvg();
    if (!info) return;
    if (s.pendingFit) {
      if (fit()) s.pendingFit = false;
    } else {
      apply();
    }
  }

  function init() {
    const { vp, cv } = els();
    if (!vp || !cv) return;

    if (!s.observer) {
      s.observer = new MutationObserver(() => requestAnimationFrame(handleMutation));
      s.observer.observe(cv, { childList: true, subtree: true });
    }

    if (vp.dataset.bound === '1') {
      handleMutation();
      return;
    }
    vp.dataset.bound = '1';

    vp.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = vp.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const factor = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      const next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, s.scale * factor));
      s.x = mx - (mx - s.x) * (next / s.scale);
      s.y = my - (my - s.y) * (next / s.scale);
      s.scale = next;
      apply();
    }, { passive: false });

    vp.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      s.dragging = true;
      s.moved = false;
      s.sx = e.clientX - s.x;
      s.sy = e.clientY - s.y;
      vp.classList.add('dragging');
    });

    window.addEventListener('mousemove', (e) => {
      if (!s.dragging) return;
      const nx = e.clientX - s.sx;
      const ny = e.clientY - s.sy;
      if (Math.hypot(nx - s.x, ny - s.y) > 4) s.moved = true;
      s.x = nx;
      s.y = ny;
      apply();
    });

    window.addEventListener('mouseup', () => {
      if (!s.dragging) return;
      s.dragging = false;
      const { vp: curVp } = els();
      if (curVp) curVp.classList.remove('dragging');
    });

    vp.addEventListener('mouseover', (e) => {
      if (s.dragging) return;
      highlightTarget(e.target);
    });

    vp.addEventListener('mouseleave', () => {
      const { cv: curCv } = els();
      clearHighlight(curCv?.querySelector('svg'));
    });

    vp.addEventListener('click', (e) => {
      if (s.moved) {
        s.moved = false;
        return;
      }
      const node = e.target.closest('.node');
      if (!node || !node.id) return;
      const m = node.id.match(/STEP_(\d+)/);
      if (m && typeof emitEvent === 'function') {
        emitEvent('graph_step_click', { idx: parseInt(m[1], 10) });
      }
    });

    handleMutation();
  }

  function onRender(autoFit) {
    s.pendingFit = Boolean(autoFit);
    init();
    setTimeout(handleMutation, 40);
    setTimeout(handleMutation, 180);
  }

  function zoomBy(factor) {
    const { vp } = els();
    if (!vp) return;
    normalizeSvg();
    const cx = vp.clientWidth / 2;
    const cy = vp.clientHeight / 2;
    const next = Math.min(MAX_SCALE, Math.max(MIN_SCALE, s.scale * factor));
    s.x = cx - (cx - s.x) * (next / s.scale);
    s.y = cy - (cy - s.y) * (next / s.scale);
    s.scale = next;
    apply();
  }

  function reset() {
    normalizeSvg();
    s.scale = 1;
    s.x = 24;
    s.y = 24;
    apply();
  }

  return { init, onRender, apply, zoomBy, reset, fit };
})();
</script>
"""

def _fmt_num(val: float, max_dec: int = 4) -> str:
    """Affiche un flottant sans zéros inutiles (ex: 420.0 -> '420', 80.50 -> '80.5')."""
    s = f"{val:.{max_dec}f}".rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def format_clock_split(machines: float) -> str:
    """
    Retourne la liste complète des machines à régler en jeu.
    - Si le reste est >= 1 % : machines à 100 % + 1 machine au pourcentage exact.
    - Si le reste est < 1 % (avec >= 1 machine pleine) : répartit (100 % + reste) à parts égales sur 2 machines.
    - Si le total est < 0,01 machine (< 1 %) : signale le plancher du jeu (1 %).
    """
    if machines <= 1e-9:
        return "0"

    full = int(math.floor(machines + 1e-9))
    rem = machines - full

    if rem >= 1.0 - 1e-6:
        full += 1
        rem = 0.0
    if rem <= 1e-6:
        return f"{full} × 100 %"

    pct = rem * 100.0

    # Cas standard : reste >= 1 %
    if pct >= 1.0 - 1e-6:
        pct_str = _fmt_num(pct, 4)
        if full == 0:
            return f"1 × {pct_str} %"
        return f"{full} × 100 % + 1 × {pct_str} %"

    # Cas reste < 1 % avec au moins 1 machine pleine : répartition symétrique sur 2 machines
    if full >= 1:
        half_pct = (100.0 + pct) / 2.0
        half_str = _fmt_num(half_pct, 4)
        rem_full = full - 1
        if rem_full == 0:
            return f"2 × {half_str} %"
        return f"{rem_full} × 100 % + 2 × {half_str} %"

    # Cas extrême : moins de 0,01 machine au total (impossible sous 1 % en jeu)
    return f"1 × 1 % (min jeu ; théorique {_fmt_num(pct, 4)} %)"

@ui.page("/")
def index() -> None:
    ui.dark_mode().enable()
    ui.add_head_html(PAN_ZOOM_HEAD)

    state = {
        "mode": "Maximiser (poids)",
        "minimize_target": "resources",
        "unlimited_inputs": False,
        "min_power_mw": 15000.0,
        "power_weight": 0.0,
        "round_mode": "ceil",
        "sink_raw_inputs": False,
        "allow_alternates": True,
        "custom_alternates": [],
        "allow_converter": False,
        "allow_packaging": False,
        "allowed_generators": list(GEN_OPTIONS.keys()),
        "excluded_machines": [],
        "targets": [{"item": "Desc_IronPlateReinforced_C", "value": 10.0}],
        "weights": [
            {"item": "Desc_IronPlateReinforced_C", "value": 2.0},
            {"item": "Desc_CopperSheet_C", "value": 1.0},
        ],
        "inputs": [
            {"item": "Desc_OreIron_C", "value": 120.0},
            {"item": "Desc_OreCopper_C", "value": 60.0},
            {"item": "Desc_Coal_C", "value": 120.0},
        ],
        "done_steps": [],
        "simplify_done": True,
        "use_map_resources": False,
        "no_nuclear_waste": True,
        "machine_precision": "2",  # "2" (pas 1%), "1" (pas 10%), "0" (entier), "none" (continu)
        "sink_surplus_threshold": 1.0,
        "belt_tier": "mk6",
        "pipe_tier": "mk2",
    }

    runtime: dict = {
        "result": None,
        "plan": None,
        "desired_items": set(),
        "info_note": "",
        "step_idx_to_id": {},
        "loading": False,
        "selected_save": None,
    }

    # --- EN-TÊTE + BARRE DE SAUVEGARDE ---
    with ui.header().classes(
        "bg-[#181818] border-b border-[#383838] items-center justify-between px-4 py-2 gap-2 flex-wrap"
    ):
        with ui.row().classes("items-center gap-3"):
            ui.icon("precision_manufacturing", color="#fa9549", size="md")
            ui.label("Satisfactory Production Optimizer").classes("text-lg font-bold tracking-wide")

        with ui.row().classes("items-center gap-2"):
            save_name_input = ui.input(placeholder="Nom du plan...").props(
                "dense outlined dark"
            ).classes("w-44")
            ui.button("Sauvegarder", icon="save", on_click=lambda: on_save_click()).props(
                "dense unelevated color=green-8"
            )
            save_select = ui.select(
                options=list_saves(),
                label="Charger",
                on_change=lambda e: runtime.__setitem__("selected_save", e.value),
            ).props("dense outlined dark clearable").classes("w-56")
            ui.button(icon="folder_open", on_click=lambda: on_load_click()).props(
                "flat dense round color=orange"
            ).tooltip("Charger la sauvegarde sélectionnée")
            ui.button(icon="delete", on_click=lambda: on_delete_save_click()).props(
                "flat dense round color=red-4"
            ).tooltip("Supprimer la sauvegarde sélectionnée")
            ui.separator().props("vertical")
            ui.button("Calculer", icon="play_arrow", on_click=lambda: run_calculation()).props(
                "color=orange-8 unelevated"
            )
            ui.button("Quitter", icon="power_settings_new", on_click=app.shutdown).props(
                "flat dense color=red-4"
            ).tooltip("Ferme l'application en arrière-plan")

    # --- PANNEAU LATÉRAL (PARAMÈTRES) ---
    with ui.left_drawer(value=True, fixed=False).props("width=370 bordered").classes(
        "bg-[#242424] p-3 gap-3"
    ):
        ui.label("1. Mode de calcul").classes("text-sm font-bold text-orange-400 uppercase")
        mode_select = ui.select(
            options=["Objectif fixe", "Maximiser (poids)", "Maximiser (Sink Points)"],
            value=state["mode"],
            on_change=lambda e: on_mode_change(e.value),
        ).classes("w-full").props("dense outlined")

        objective_container = ui.column().classes("w-full gap-2")

        ui.separator().classes("my-1")

        with ui.row().classes("w-full items-center justify-between"):
            ui.label("2. Entrées disponibles").classes("text-sm font-bold text-orange-400 uppercase")
            custom_inputs_actions = ui.row().classes("items-center gap-1")
            with custom_inputs_actions:
                ui.button(icon="delete_sweep", on_click=lambda: clear_inputs()).props(
                    "flat dense round size=sm color=grey"
                ).tooltip("Vider les entrées")
                ui.button(icon="add", on_click=lambda: add_input_row()).props(
                    "flat dense round size=sm"
                ).tooltip("Ajouter une ressource")

        use_map_switch = ui.switch(
            "Toutes les ressources de la map",
            value=state["use_map_resources"],
            on_change=lambda e: on_toggle_map_resources(e.value),
        ).props("dense color=orange")

        unlimited_switch = ui.switch(
            "Ressources brutes illimitées (Objectif fixe)",
            value=state["unlimited_inputs"],
            on_change=lambda e: on_toggle_unlimited(e.value),
        ).props("dense color=orange")

        ui.label("Eau : illimitée (recyclage prioritaire, prélèvement minimisé).").classes(
            "text-xs text-blue-300"
        )

        inputs_container = ui.column().classes("w-full gap-1")

        ui.separator().classes("my-1")

        with ui.expansion("3. Filtres (Alternatives, Converter, Générateurs)", icon="tune").classes(
            "w-full bg-[#2b2b2b] rounded border border-[#3c3c3c]"
        ):
            with ui.column().classes("w-full gap-2 p-1"):
                allow_alt_switch = ui.switch(
                    "Autoriser recettes alternatives",
                    value=state["allow_alternates"],
                    on_change=lambda e: set_state("allow_alternates", e.value),
                ).props("dense color=orange")

                custom_alt_select = ui.select(
                    options=ALT_OPTIONS,
                    value=state["custom_alternates"],
                    label="Alternatives spécifiques (vide = toutes)",
                    multiple=True,
                    with_input=True,
                    on_change=lambda e: set_state("custom_alternates", e.value or []),
                ).classes("w-full").props("dense outlined use-chips clearable")

                allow_conv_switch = ui.switch(
                    "Autoriser le Converter",
                    value=state["allow_converter"],
                    on_change=lambda e: set_state("allow_converter", e.value),
                ).props("dense color=orange")

                allow_pack_switch = ui.switch(
                    "Autoriser le Packager",
                    value=state["allow_packaging"],
                    on_change=lambda e: set_state("allow_packaging", e.value),
                ).props("dense color=orange")
                
                no_waste_switch = ui.switch(
                    "Zéro déchet nucléaire (retraiter / sink obligatoire)",
                    value=state["no_nuclear_waste"],
                    on_change=lambda e: set_state("no_nuclear_waste", e.value),
                ).props("dense color=green")
                ui.select(
                    options={
                        "4": "4 décimales (pas de 0,01 %)",
                        "3": "3 décimales (pas de 0,1 % — recommandé)",
                        "2": "2 décimales (pas de 1 %)",
                        "1": "1 décimale (pas de 10 %)",
                        "0": "Machines entières (100 % uniquement)",
                        "none": "Continu (flottant brut)",
                    },
                    value=state["machine_precision"],
                    label="Précision du nombre de machines",
                    on_change=lambda e: set_state("machine_precision", e.value),
                ).classes("w-full").props("dense outlined")

                allowed_gen_select = ui.select(
                    options=GEN_OPTIONS,
                    value=state["allowed_generators"],
                    label="Générateurs autorisés",
                    multiple=True,
                    on_change=lambda e: set_state("allowed_generators", e.value or []),
                ).classes("w-full").props("dense outlined use-chips")

                excluded_mach_select = ui.select(
                    options=MACHINE_OPTIONS,
                    value=state["excluded_machines"],
                    label="Machines exclues",
                    multiple=True,
                    with_input=True,
                    on_change=lambda e: set_state("excluded_machines", e.value or []),
                ).classes("w-full").props("dense outlined use-chips clearable")

        with ui.row().classes("w-full gap-2 no-wrap mt-1"):
            belt_select = ui.select(
                options={k: f"{lbl} ({cap:.0f}/m)" for k, (lbl, cap) in BELT_TIERS.items()},
                value=state["belt_tier"],
                label="Convoyeur max",
                on_change=lambda e: on_logistics_tier_change("belt_tier", e.value),
            ).classes("w-1/2").props("dense outlined")

            pipe_select = ui.select(
                options={k: f"{lbl}" for k, (lbl, _) in PIPE_TIERS.items()},
                value=state["pipe_tier"],
                label="Tuyau max",
                on_change=lambda e: on_logistics_tier_change("pipe_tier", e.value),
            ).classes("w-1/2").props("dense outlined")
        
        ui.button("Calculer le plan", icon="calculate", on_click=lambda: run_calculation()).classes(
            "w-full mt-2"
        ).props("color=orange-8 unelevated")

    # --- ZONE PRINCIPALE ---
    with ui.column().classes("w-full p-4 gap-3"):
        status_banner = ui.label("Configure tes entrées puis clique sur Calculer.").classes(
            "text-sm text-gray-300"
        )

        with ui.row().classes("w-full gap-3 flex-wrap"):
            kpi_obj = _kpi_card("Objectif / Statut", "—")
            kpi_power = _kpi_card("Puissance produite", "0 MW")
            kpi_machines = _kpi_card("Bâtiments (restants / total)", "0 / 0")
            kpi_sink = _kpi_card("AWESOME Sink", "0 pts/min")

        with ui.tabs().classes("w-full bg-[#2b2b2b] rounded-t border border-[#3c3c3c]") as tabs:
            tab_graph = ui.tab("Network graph", icon="hub")
            tab_tree = ui.tab("Tree list", icon="format_list_bulleted")
            tab_items = ui.tab("Items", icon="build")
            tab_buildings = ui.tab("Buildings", icon="factory")
            tab_logistics = ui.tab("Logistique", icon="alt_route")

        with ui.tab_panels(tabs, value=tab_graph).classes(
            "w-full bg-[#242424] rounded-b border-x border-b border-[#3c3c3c] p-3"
        ):
            # Onglet 1 : Network graph (pan/zoom souris + clic sur cases)
            with ui.tab_panel(tab_graph):
                with ui.row().classes("w-full items-center justify-between mb-2 flex-wrap gap-2"):
                    ui.label(
                        "Molette : zoom • Glisser : déplacer • Survol : surligner les flux • Clic sur une machine : marquer Fait / Déplier"
                    ).classes("text-xs text-gray-400")
                    with ui.row().classes("items-center gap-2"):
                        simplify_switch = ui.switch(
                            "Simplifier les étapes faites",
                            value=state["simplify_done"],
                            on_change=lambda e: on_toggle_simplify(e.value),
                        ).props("dense color=green")
                        sink_thresh_input = ui.number(
                            label="Surplus → Sink (≤ /min)",
                            value=state["sink_surplus_threshold"],
                            min=0,
                            step=0.1,
                            on_change=lambda e: on_change_sink_threshold(e.value),
                        ).props("dense outlined dark").classes("w-36")
                        ui.button(
                            icon="zoom_out",
                            on_click=lambda: ui.run_javascript("window.SatGraph.zoomBy(0.85)"),
                        ).props("flat dense")
                        ui.html('<span id="graph-zoom-label" class="text-xs w-10 text-center inline-block">100%</span>')
                        ui.button(
                            icon="zoom_in",
                            on_click=lambda: ui.run_javascript("window.SatGraph.zoomBy(1.18)"),
                        ).props("flat dense")
                        ui.button(
                            "Ajuster",
                            icon="fit_screen",
                            on_click=lambda: ui.run_javascript("window.SatGraph.fit()"),
                        ).props("flat dense size=sm color=orange")
                        ui.button(
                            "100%",
                            on_click=lambda: ui.run_javascript("window.SatGraph.reset()"),
                        ).props("flat dense size=sm color=grey")

                done_chips_row = ui.row().classes("w-full items-center gap-1 flex-wrap mb-2")

                with ui.element("div").props('id="graph-viewport"').classes("rounded border border-[#353535]"):
                    graph_canvas = ui.element("div").props('id="graph-canvas"')

            # Onglet 2 : Tree list
            with ui.tab_panel(tab_tree):
                tree_container = ui.column().classes("w-full gap-2")

            # Onglet 3 : Items
            with ui.tab_panel(tab_items):
                items_table_ui = ui.table(
                    columns=[
                        {"name": "name", "label": "Item", "field": "name", "align": "left", "sortable": True},
                        {"name": "role", "label": "Rôle", "field": "role", "align": "left", "sortable": True},
                        {"name": "input", "label": "Entrée", "field": "input", "align": "right", "sortable": True},
                        {"name": "produced", "label": "Produit (brut)", "field": "produced", "align": "right", "sortable": True},
                        {"name": "consumed", "label": "Consommé", "field": "consumed", "align": "right", "sortable": True},
                        {"name": "output", "label": "Sortie nette", "field": "output", "align": "right", "sortable": True},
                        {"name": "unit", "label": "Unité", "field": "unit", "align": "left"},
                        {"name": "sink_points", "label": "Sink pts/min", "field": "sink_points", "align": "right", "sortable": True},
                    ],
                    rows=[],
                    row_key="id",
                ).classes("w-full").props("dense flat bordered")

            # Onglet 4 : Buildings
            with ui.tab_panel(tab_buildings):
                buildings_table_ui = ui.table(
                    columns=[
                        {"name": "machine", "label": "Bâtiment", "field": "machine", "align": "left", "sortable": True},
                        {"name": "kind", "label": "Type", "field": "kind", "align": "left", "sortable": True},
                        {"name": "remaining_ceil", "label": "Restant à poser", "field": "remaining_ceil", "align": "right", "sortable": True},
                        {"name": "remaining_exact", "label": "Restant (100%)", "field": "remaining_exact", "align": "right", "sortable": True},
                        {"name": "ceil_count", "label": "Total (entier)", "field": "ceil_count", "align": "right", "sortable": True},
                        {"name": "details", "label": "Détail (✓ fait, ↳ inclus)", "field": "details", "align": "left"},
                    ],
                    rows=[],
                    row_key="machine",
                ).classes("w-full").props("dense flat bordered")
            
            # Onglet 5 : Logistique (Manifold, lignes pleines / restes, splitters, jonctions)
            with ui.tab_panel(tab_logistics):
                with ui.row().classes("w-full gap-3 flex-wrap mb-3"):
                    kpi_splitters = _kpi_card("Splitters (rest. / tot.)", "0 / 0")
                    kpi_mergers = _kpi_card("Mergers (rest. / tot.)", "0 / 0")
                    kpi_smart_splitters = _kpi_card("Smart Splitters (Sink)", "0 / 0")
                    kpi_junctions = _kpi_card("Jonctions tuyaux", "0 / 0")

                logistics_alerts_col = ui.column().classes("w-full gap-1 mb-2")

                logistics_table_ui = ui.table(
                    columns=[
                        {"name": "item", "label": "Ressource", "field": "item", "align": "left", "sortable": True},
                        {"name": "medium", "label": "Support", "field": "medium", "align": "left", "sortable": True},
                        {"name": "source", "label": "Source", "field": "source", "align": "left", "sortable": True},
                        {"name": "destination", "label": "Destination", "field": "destination", "align": "left", "sortable": True},
                        {"name": "rate_str", "label": "Débit", "field": "rate_str", "align": "right", "sortable": True},
                        {"name": "lines_str", "label": "Lignes", "field": "lines_str", "align": "left", "sortable": True},
                        {"name": "routing", "label": "Routage Manifold", "field": "routing", "align": "left"},
                    ],
                    rows=[],
                    row_key="id",
                ).classes("w-full").props("dense flat bordered")

    # --- GESTION DES ÉVÉNEMENTS ---
    def set_state(key: str, val, refresh_inputs: bool = False) -> None:
        if runtime["loading"]:
            return
        state[key] = val
        if refresh_inputs:
            render_inputs()

    def on_mode_change(new_mode: str) -> None:
        if runtime["loading"]:
            return
        state["mode"] = new_mode
        if new_mode != "Objectif fixe":
            state["unlimited_inputs"] = False
            unlimited_switch.set_value(False)
        unlimited_switch.set_visibility(new_mode == "Objectif fixe")
        render_objectives()
        render_inputs()

    def on_toggle_simplify(val: bool) -> None:
        if runtime["loading"]:
            return
        state["simplify_done"] = bool(val)
        render_results(reset_view=False)
    
    def on_logistics_tier_change(key: str, val: str) -> None:
        if runtime["loading"]:
            return
        state[key] = val
        render_results(reset_view=False)
        
    def on_change_sink_threshold(val) -> None:
        if runtime["loading"]:
            return
        state["sink_surplus_threshold"] = max(0.0, float(val or 0.0))
        render_results(reset_view=False)

    def toggle_step_done(step_id: str) -> None:
        done_list: list[str] = state["done_steps"]
        if step_id in done_list:
            done_list.remove(step_id)
        else:
            done_list.append(step_id)
        render_results(reset_view=False)

    def on_graph_step_click(args: dict) -> None:
        idx = args.get("idx") if isinstance(args, dict) else None
        step_id = runtime["step_idx_to_id"].get(idx)
        if step_id:
            toggle_step_done(step_id)

    ui.on("graph_step_click", lambda e: on_graph_step_click(e.args))

    def add_item_row(list_key: str, default_val: float = 1.0) -> None:
        state[list_key].append({"item": "Desc_IronPlate_C", "value": default_val})
        render_objectives()

    def remove_item_row(list_key: str, idx: int) -> None:
        if 0 <= idx < len(state[list_key]):
            state[list_key].pop(idx)
            render_objectives()

    def add_input_row() -> None:
        state["inputs"].append({"item": "Desc_OreIron_C", "value": 120.0})
        render_inputs()

    def remove_input_row(idx: int) -> None:
        if 0 <= idx < len(state["inputs"]):
            state["inputs"].pop(idx)
            render_inputs()

    def on_toggle_map_resources(val: bool) -> None:
        if runtime["loading"]:
            return
        state["use_map_resources"] = bool(val)
        if val and state["unlimited_inputs"]:
            state["unlimited_inputs"] = False
            unlimited_switch.set_value(False)
        render_inputs()

    def on_toggle_unlimited(val: bool) -> None:
        if runtime["loading"]:
            return
        state["unlimited_inputs"] = bool(val)
        if val and state["use_map_resources"]:
            state["use_map_resources"] = False
            use_map_switch.set_value(False)
        render_inputs()
    

    def clear_inputs() -> None:
        state["inputs"] = []
        render_inputs()

    # --- SAUVEGARDE / CHARGEMENT ---
    def refresh_saves_dropdown(selected: str | None = None) -> None:
        opts = list_saves()
        save_select.options = opts
        save_select.set_value(selected if selected in opts else None)
        save_select.update()

    def on_save_click() -> None:
        name = (save_name_input.value or "").strip()
        if not name:
            name = f"Plan_{state['mode']}"
            save_name_input.set_value(name)
        stem = save_project(
            name=name,
            ui_state=state,
            result=runtime["result"],
            desired_items=runtime["desired_items"],
            info_note=runtime["info_note"],
        )
        refresh_saves_dropdown(selected=stem)
        ui.notify(f"Sauvegardé dans data/saves/{stem}.json", type="positive")

    def on_load_click() -> None:
        stem = runtime["selected_save"] or save_select.value
        if not stem:
            ui.notify("Choisis d'abord une sauvegarde dans la liste.", type="warning")
            return
        try:
            loaded = load_project(stem, DATA)
        except Exception as exc:
            ui.notify(str(exc), type="negative")
            return

        runtime["loading"] = True
        try:
            saved_state = loaded.get("state", {})
            for k in state:
                if k in saved_state:
                    state[k] = saved_state[k]

            save_name_input.set_value(loaded.get("name", stem))
            mode_select.set_value(state["mode"])
            unlimited_switch.set_value(state["unlimited_inputs"])
            unlimited_switch.set_visibility(state["mode"] == "Objectif fixe")
            use_map_switch.set_value(state["use_map_resources"])
            no_waste_switch.set_value(state["no_nuclear_waste"])
            allow_alt_switch.set_value(state["allow_alternates"])
            custom_alt_select.set_value(state["custom_alternates"])
            allow_conv_switch.set_value(state["allow_converter"])
            allow_pack_switch.set_value(state["allow_packaging"])
            allowed_gen_select.set_value(state["allowed_generators"])
            excluded_mach_select.set_value(state["excluded_machines"])
            simplify_switch.set_value(state["simplify_done"])
            belt_select.set_value(state["belt_tier"])
            pipe_select.set_value(state["pipe_tier"])

            render_objectives()
            render_inputs()

            res_obj: OptimizationResult | None = loaded.get("result_obj")
            runtime["result"] = res_obj
            runtime["desired_items"] = set(loaded.get("desired_items", []))
            runtime["info_note"] = loaded.get("info_note", "Plan chargé.")
            runtime["plan"] = (
                build_plan(res_obj, DATA, desired_items=runtime["desired_items"])
                if (res_obj and res_obj.success)
                else None
            )
        finally:
            runtime["loading"] = False

        render_results(reset_view=True)
        ui.notify(f"Sauvegarde « {loaded.get('name', stem)} » chargée.", type="positive")

    def on_delete_save_click() -> None:
        stem = runtime["selected_save"] or save_select.value
        if not stem:
            return
        delete_project(stem)
        runtime["selected_save"] = None
        refresh_saves_dropdown()
        ui.notify("Sauvegarde supprimée.", type="info")

    # --- RENDU DES PANNEAUX DYNAMIQUES ---
    def render_objectives() -> None:
        objective_container.clear()
        mode = state["mode"]
        with objective_container:
            if mode == "Objectif fixe":
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Items ciblés (/min)").classes("text-xs text-gray-300 font-semibold")
                    ui.button(icon="add", on_click=lambda: add_item_row("targets", 10.0)).props(
                        "flat dense round size=sm"
                    )
                for idx, row in enumerate(state["targets"]):
                    with ui.row().classes("w-full items-center gap-1 no-wrap"):
                        ui.select(
                            options=ITEM_OPTIONS,
                            value=row["item"],
                            with_input=True,
                            on_change=lambda e, i=idx: state["targets"][i].__setitem__("item", e.value),
                        ).classes("flex-1").props("dense outlined")
                        ui.number(
                            value=row["value"],
                            min=0,
                            step=1,
                            on_change=lambda e, i=idx: state["targets"][i].__setitem__(
                                "value", float(e.value or 0)
                            ),
                        ).classes("w-20").props("dense outlined")
                        ui.button(
                            icon="close", on_click=lambda _, i=idx: remove_item_row("targets", i)
                        ).props("flat dense round size=xs color=grey")

                ui.number(
                    label="Puissance cible minimale (MW)",
                    value=state["min_power_mw"],
                    min=0,
                    on_change=lambda e: set_state("min_power_mw", float(e.value or 0)),
                ).classes("w-full").props("dense outlined")

                ui.radio(
                    options={"resources": "Minimiser ressources", "machines": "Minimiser machines"},
                    value=state["minimize_target"],
                    on_change=lambda e: set_state("minimize_target", e.value),
                ).props("inline dense color=orange")

            elif mode == "Maximiser (poids)":
                with ui.row().classes("w-full items-center justify-between"):
                    ui.label("Items à maximiser (poids)").classes("text-xs text-gray-300 font-semibold")
                    ui.button(icon="add", on_click=lambda: add_item_row("weights", 1.0)).props(
                        "flat dense round size=sm"
                    )
                for idx, row in enumerate(state["weights"]):
                    with ui.row().classes("w-full items-center gap-1 no-wrap"):
                        ui.select(
                            options=ITEM_OPTIONS,
                            value=row["item"],
                            with_input=True,
                            on_change=lambda e, i=idx: state["weights"][i].__setitem__("item", e.value),
                        ).classes("flex-1").props("dense outlined")
                        ui.number(
                            value=row["value"],
                            min=0,
                            step=0.5,
                            on_change=lambda e, i=idx: state["weights"][i].__setitem__(
                                "value", float(e.value or 0)
                            ),
                        ).classes("w-20").props("dense outlined")
                        ui.button(
                            icon="close", on_click=lambda _, i=idx: remove_item_row("weights", i)
                        ).props("flat dense round size=xs color=grey")

                with ui.row().classes("w-full gap-2 no-wrap"):
                    ui.number(
                        label="Poids Puissance (MW)",
                        value=state["power_weight"],
                        min=0,
                        step=0.5,
                        on_change=lambda e: set_state("power_weight", float(e.value or 0)),
                    ).classes("w-1/2").props("dense outlined")
                    ui.number(
                        label="Puissance min (MW)",
                        value=state["min_power_mw"],
                        min=0,
                        on_change=lambda e: set_state("min_power_mw", float(e.value or 0)),
                    ).classes("w-1/2").props("dense outlined")

                ui.select(
                    options={
                        "ceil": "Arrondi entier sup (⌈⌉)",
                        "floor": "Arrondi entier inf (⌊⌋)",
                        "none": "Aucun (continu exact)",
                    },
                    value=state["round_mode"],
                    label="Arrondi de production",
                    on_change=lambda e: set_state("round_mode", e.value),
                ).classes("w-full").props("dense outlined")

            else:
                with ui.row().classes("w-full gap-2 no-wrap"):
                    ui.number(
                        label="Puissance min (MW)",
                        value=state["min_power_mw"],
                        min=0,
                        on_change=lambda e: set_state("min_power_mw", float(e.value or 0)),
                    ).classes("w-1/2").props("dense outlined")
                    ui.number(
                        label="Poids Puissance (MW)",
                        value=state["power_weight"],
                        min=0,
                        on_change=lambda e: set_state("power_weight", float(e.value or 0)),
                    ).classes("w-1/2").props("dense outlined")

                ui.switch(
                    "Autoriser le broyage direct des entrées brutes",
                    value=state["sink_raw_inputs"],
                    on_change=lambda e: set_state("sink_raw_inputs", e.value),
                ).props("dense color=orange")

    def render_inputs() -> None:
        inputs_container.clear()
        is_custom = not state["use_map_resources"] and not (
            state["mode"] == "Objectif fixe" and state["unlimited_inputs"]
        )
        custom_inputs_actions.set_visibility(is_custom)

        if state["mode"] == "Objectif fixe" and state["unlimited_inputs"]:
            with inputs_container:
                ui.label("Extraction libre sur les 13 ressources brutes officielles.").classes(
                    "text-xs text-gray-400 italic"
                )
            return

        if state["use_map_resources"]:
            map_items = {
                k: v for k, v in MAP_RESOURCES_LIMITS.items() if k not in DEFAULT_UNLIMITED_INPUTS
            }
            with inputs_container:
                with ui.expansion(
                    f"Map complète active ({len(map_items)} ressources)", icon="public"
                ).classes("w-full bg-[#2b2b2b] rounded border border-[#3c3c3c]").props("dense"):
                    with ui.grid(columns=2).classes("w-full gap-x-3 gap-y-1 p-2 text-xs text-gray-300"):
                        for item_id, qty in map_items.items():
                            name = DATA.items.get(item_id, {}).get("name", item_id)
                            ui.label(name).classes("truncate")
                            ui.label(f"{qty:,.0f} {get_item_unit(DATA, item_id)}").classes(
                                "text-right text-orange-300 font-mono"
                            )
            return

        with inputs_container:
            for idx, row in enumerate(state["inputs"]):
                with ui.row().classes("w-full items-center gap-1 no-wrap"):
                    ui.select(
                        options=ITEM_OPTIONS,
                        value=row["item"],
                        with_input=True,
                        on_change=lambda e, i=idx: state["inputs"][i].__setitem__("item", e.value),
                    ).classes("flex-1").props("dense outlined")
                    ui.number(
                        value=row["value"],
                        min=0,
                        step=30,
                        on_change=lambda e, i=idx: state["inputs"][i].__setitem__(
                            "value", float(e.value or 0)
                        ),
                    ).classes("w-20").props("dense outlined")
                    ui.button(
                        icon="close", on_click=lambda _, i=idx: remove_input_row(i)
                    ).props("flat dense round size=xs color=grey")

    # --- CALCUL & RENDU DES RÉSULTATS ---
    def run_calculation() -> None:
        rf = RecipeFilter(
            allow_alternates=state["allow_alternates"],
            allowed_alternates=set(state["custom_alternates"]) if state["custom_alternates"] else None,
            allow_converter=state["allow_converter"],
            allow_packaging=state["allow_packaging"],
            allowed_generators=set(state["allowed_generators"]),
            excluded_machines=set(state["excluded_machines"]),
            no_nuclear_waste=state["no_nuclear_waste"],
        )

        if state["use_map_resources"]:
            input_limits = {
                k: float(v)
                for k, v in MAP_RESOURCES_LIMITS.items()
                if k not in DEFAULT_UNLIMITED_INPUTS
            }
        else:
            input_limits = {}
            for row in state["inputs"]:
                if row["item"] and row["value"] > 0:
                    input_limits[row["item"]] = input_limits.get(row["item"], 0.0) + float(row["value"])

        mode = state["mode"]
        machine_decimals = (
            None if state["machine_precision"] == "none" else int(state["machine_precision"])
        )
        desired_items: set[str] = set()
        info_note = ""

        try:
            if mode == "Objectif fixe":
                targets: dict[str, float] = {}
                for row in state["targets"]:
                    if row["item"] and row["value"] > 0:
                        targets[row["item"]] = targets.get(row["item"], 0.0) + float(row["value"])
                desired_items = set(targets.keys())
                res = solve_target(
                    data=DATA,
                    targets=targets,
                    input_limits=None if state["unlimited_inputs"] else input_limits,
                    min_power_mw=state["min_power_mw"],
                    recipe_filter=rf,
                    minimize=state["minimize_target"],
                    machine_decimals=machine_decimals,
                )
                info_note = "Objectif fixe résolu."

            elif mode == "Maximiser (poids)":
                weights: dict[str, float] = {}
                for row in state["weights"]:
                    if row["item"] and row["value"] > 0:
                        weights[row["item"]] = weights.get(row["item"], 0.0) + float(row["value"])
                desired_items = set(weights.keys())

                if state["round_mode"] in {"ceil", "floor"}:
                    cont, r_targets, r_power, res = solve_maximize_rounded(
                        data=DATA,
                        input_limits=input_limits,
                        weights=weights,
                        power_weight=state["power_weight"],
                        round_mode=state["round_mode"],
                        min_power_mw=state["min_power_mw"],
                        recipe_filter=rf,
                        machine_decimals=machine_decimals,
                    )
                    if cont.success and res.success:
                        cont_summary = ", ".join(
                            f"{DATA.items[k]['name']}: {cont.outputs_produced.get(k, 0):.2f} -> {int(v)}"
                            for k, v in r_targets.items()
                        )
                        label_mode = "sup" if state["round_mode"] == "ceil" else "inf"
                        info_note = f"Arrondi {label_mode} ({cont_summary or f'{r_power:.0f} MW'})."
                        if res.input_overflow:
                            ov_txt = ", ".join(
                                f"+{v:.2f} {DATA.items.get(k, {}).get('name', k)}"
                                for k, v in res.input_overflow.items()
                            )
                            info_note += f" | Surplus requis : {ov_txt}"
                            ui.notify(f"Arrondi sup : dépassement requis ({ov_txt})", type="warning")
                else:
                    res = solve_maximize(
                        data=DATA,
                        input_limits=input_limits,
                        weights=weights,
                        power_weight=state["power_weight"],
                        min_power_mw=state["min_power_mw"],
                        recipe_filter=rf,
                        machine_decimals=machine_decimals,
                    )
                    info_note = "Maximum continu trouvé."

            else:
                res = solve_maximize(
                    data=DATA,
                    input_limits=input_limits,
                    power_weight=state["power_weight"],
                    use_sink_points=True,
                    sink_raw_inputs=state["sink_raw_inputs"],
                    min_power_mw=state["min_power_mw"],
                    recipe_filter=rf,
                    machine_decimals=machine_decimals,
                )
                info_note = "Maximum AWESOME Sink Points trouvé."
        except Exception as exc:
            ui.notify(str(exc), type="negative")
            return

        runtime["result"] = res
        runtime["desired_items"] = desired_items
        runtime["info_note"] = info_note

        if not res.success:
            runtime["plan"] = None
            status_banner.set_text(f"Aucune solution trouvée : {res.status}")
            kpi_obj.set_text("Infaisable")
            ui.notify("Impossible d'atteindre l'objectif avec ces limites.", type="warning")
            return

        plan = build_plan(res, DATA, desired_items=desired_items)
        runtime["plan"] = plan
        # Conserve uniquement les étapes faites encore présentes dans le nouveau plan
        active_ids = {s["id"] for s in plan["steps"]}
        state["done_steps"] = [sid for sid in state["done_steps"] if sid in active_ids]
        render_results(reset_view=True)

    def render_results(reset_view: bool = False) -> None:
        res: OptimizationResult | None = runtime["result"]
        plan: dict | None = runtime["plan"]
        if not res or not res.success or not plan:
            return

        view = simplify_plan(
            plan=plan,
            done_steps=set(state["done_steps"]),
            data=DATA,
            collapse=state["simplify_done"],
        )
        summary = plan["summary"]
        
        logistics = compute_logistics(
            plan=plan,
            view=view,
            data=DATA,
            belt_tier=state["belt_tier"],
            pipe_tier=state["pipe_tier"],
            sink_surplus_threshold=state["sink_surplus_threshold"],
            fmt_num=_fmt_num,
        )

        done_count = len(view["valid_done"])
        total_steps = len(plan["steps"])
        status_banner.set_text(
            f"{runtime['info_note']} • Progression : {done_count}/{total_steps} étape(s) faite(s)"
        )
        kpi_obj.set_text(f"{res.objective_value:.2f}" if res.objective_value is not None else "OK")
        kpi_power.set_text(f"{summary['power_produced_mw']:.1f} MW")
        kpi_machines.set_text(
            f"{view['remaining_buildings_ceil']} / {summary['total_buildings_ceil']}"
        )
        kpi_sink.set_text(f"{summary['sink_points_per_min']:,.0f} pts/min")

        # Chips des étapes déjà faites (clic pour déplier / réafficher)
        done_chips_row.clear()
        step_by_id = {s["id"]: s for s in plan["steps"]}
        if view["valid_done"]:
            with done_chips_row:
                ui.label("Fait ✓ (clic pour remettre en non fait) :").classes("text-xs text-green-300")
                for sid in state["done_steps"]:
                    s = step_by_id.get(sid)
                    if not s:
                        continue
                    ui.chip(
                        s["name"],
                        icon="check_circle",
                        color="green-9",
                        text_color="white",
                        on_click=lambda _, step_id=sid: toggle_step_done(step_id),
                    ).props("dense clickable")
                ui.button(
                    "Tout déplier",
                    on_click=lambda: (state["done_steps"].clear(), render_results(reset_view=False)),
                ).props("flat dense size=xs color=grey")

        # 1. Graphe SVG par étapes (routage orthogonal sans chevauchement)
        svg_code, step_idx_to_id = generate_svg_graph(
            plan,
            view,
            DATA,
            fmt_num=_fmt_num,
            sink_surplus_threshold=state["sink_surplus_threshold"],
            belt_tier=state["belt_tier"],
            pipe_tier=state["pipe_tier"],
        )
        runtime["step_idx_to_id"] = step_idx_to_id
        graph_canvas.clear()
        with graph_canvas:
            try:
                ui.html(svg_code, sanitize=False)
            except TypeError:
                ui.html(svg_code)

        ui.run_javascript(f"window.SatGraph.onRender({'true' if reset_view else 'false'});")

        # 2. Tree list avec cases à cocher Fait / Non fait
        tree_container.clear()
        with tree_container:
            by_depth: dict[int, list[dict]] = {}
            for s in plan["steps"]:
                by_depth.setdefault(s["depth"], []).append(s)

            for d in sorted(by_depth.keys()):
                ui.label(f"Étape {d + 1}").classes("text-xs font-bold uppercase text-orange-400 mt-2")
                for s in by_depth[d]:
                    sid = s["id"]
                    is_done = sid in view["valid_done"]
                    is_hidden = sid in view["hidden_step_ids"]

                    card_cls = "w-full p-3 border rounded "
                    if is_done:
                        card_cls += "bg-[#1a2e20] border-green-600"
                    elif is_hidden:
                        card_cls += "bg-[#232323] border-[#333] opacity-55"
                    else:
                        card_cls += "sat-card"

                    with ui.card().classes(card_cls):
                        with ui.row().classes("w-full items-center justify-between no-wrap"):
                            with ui.row().classes("items-center gap-2"):
                                ui.checkbox(
                                    value=is_done,
                                    on_change=lambda _, step_id=sid: toggle_step_done(step_id),
                                ).props("dense color=green")
                                badge = f" (+{s['power_mw']:.1f} MW)" if s["power_mw"] > 0 else ""
                                cycle_tag = " ⟳" if s.get("in_cycle") else ""
                                title = f"x{_fmt_num(s['machines'], 4)} {s['machine_name']} — {s['name']}{badge}{cycle_tag}"
                                lbl = ui.label(title).classes("font-semibold text-sm")
                                if is_done:
                                    lbl.classes("text-green-300")
                            status_txt = (
                                "Fait ✓"
                                if is_done
                                else (
                                    "Inclus en amont ↳"
                                    if is_hidden
                                    else f"{math.ceil(s['machines'] - 1e-9)} bât. ({format_clock_split(s['machines'])})"
                                )
                            )
                            ui.label(status_txt).classes("text-xs text-gray-300")

                        with ui.row().classes("w-full gap-6 text-xs text-gray-300 mt-1 pl-8"):
                            if s["inputs"]:
                                ins = ", ".join(f"{k}: {v}" for k, v in s["inputs"].items())
                                ui.label(f"Entrées : {ins}")
                            if s["outputs"]:
                                outs = ", ".join(f"{k}: {v}" for k, v in s["outputs"].items())
                                ui.label(f"Sorties : {outs}")

                        # <-- ICI (à 24 espaces, juste après la ligne 1320)
                        slog = logistics["step_logistics"].get(sid)
                        if slog:
                            with ui.row().classes("w-full gap-4 text-xs text-cyan-300 mt-1 pl-8 flex-wrap"):
                                ui.label(f"Manifold : {slog['row_split']}")
                                ui.label(f"Quincaillerie : {slog['hw_summary']}").classes("text-gray-400")
                                if slog["needs_vip"]:
                                    ui.label("⚠ Jonction VIP (fluide recyclé)").classes("text-amber-300 font-semibold")
                            for w_txt in slog["warnings"]:
                                ui.label(f"⚠ {w_txt}").classes("text-xs text-red-400 pl-8")

        # 3 & 4. Tables Items et Buildings

        # 3 & 4. Tables Items et Buildings
        items_table_ui.rows = plan["items_table"]
        items_table_ui.update()
        # Liste complète des machines avec réglages exacts par type de bâtiment
        details_by_machine: dict[str, list[str]] = {}
        for s in plan["steps"]:
            m_name = s["machine_name"]
            details_by_machine.setdefault(m_name, []).append(
                f"{s['name']} [{format_clock_split(s['machines'])}]"
            )

        buildings_rows = []
        buildings_table_ui.rows = buildings_rows
        for row in view.get("buildings_table", plan["buildings_table"]):
            r_copy = dict(row)
            r_copy["exact_count"] = _fmt_num(float(row["exact_count"]), 4)
            if row["machine"] in details_by_machine:
                r_copy["details"] = "  •  ".join(details_by_machine[row["machine"]])
            buildings_rows.append(r_copy)

        buildings_rows.extend(logistics["hardware_rows"])
        buildings_table_ui.rows = buildings_rows
        buildings_table_ui.update()
        
        # 5. Onglet Logistique
        tlog = logistics["totals"]
        kpi_splitters.set_text(f"{tlog['splitters_rem']} / {tlog['splitters_total']}")
        kpi_mergers.set_text(f"{tlog['mergers_rem']} / {tlog['mergers_total']}")
        kpi_smart_splitters.set_text(f"{tlog['smart_splitters_rem']} / {tlog['smart_splitters_total']}")
        kpi_junctions.set_text(f"{tlog['junctions_rem']} / {tlog['junctions_total']}")

        logistics_alerts_col.clear()
        with logistics_alerts_col:
            for msg in logistics["capacity_warnings"]:
                ui.label(f"⚠ Capacité dépassée : {msg}").classes(
                    "text-xs text-red-300 bg-red-950/50 border border-red-700 rounded px-3 py-1 w-full"
                )
            for msg in logistics["vip_warnings"]:
                ui.label(f"ℹ {msg}").classes(
                    "text-xs text-amber-200 bg-amber-950/40 border border-amber-700 rounded px-3 py-1 w-full"
                )

        logistics_table_ui.rows = logistics["flows_table"]
        logistics_table_ui.update()

    # Initialisation
    unlimited_switch.set_visibility(state["mode"] == "Objectif fixe")
    render_objectives()
    render_inputs()
    run_calculation()


def _kpi_card(title: str, initial: str):
    with ui.card().classes("sat-card px-4 py-2 min-w-[170px] flex-1"):
        ui.label(title).classes("text-xs text-gray-400")
        val = ui.label(initial).classes("text-lg font-bold text-orange-300")
    return val


if __name__ == "__main__":
    multiprocessing.freeze_support()
    ui.run(
        title="Satisfactory Production Optimizer",
        dark=True,
        reload=False,
        native=False,
        show=True,
        port=native.find_open_port(),
    )