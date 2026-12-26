from __future__ import annotations

from dataclasses import dataclass

from nicegui import ui


@dataclass
class KpiWidgets:
    obj: ui.label
    power: ui.label
    power_cons: ui.label
    machines: ui.label
    somersloops: ui.label
    somersloops_sub: ui.label
    sink: ui.label


def kpi_card(title: str, initial: str, value_color: str = "text-orange-300") -> ui.label:
    with ui.card().classes("sat-card px-4 py-2 min-w-[165px] flex-1"):
        ui.label(title).classes("text-xs text-gray-400")
        val = ui.label(initial).classes(f"text-lg font-bold {value_color}")
    return val


def build_kpi_row() -> KpiWidgets:
    with ui.row().classes("w-full gap-3 flex-wrap"):
        kpi_obj = kpi_card("Objectif / Statut", "—")

        with ui.card().classes("sat-card px-4 py-2 min-w-[230px] flex-1"):
            ui.label("Puissance (prod. / conso est.)").classes("text-xs text-gray-400")
            with ui.row().classes("items-baseline gap-3 flex-wrap"):
                kpi_power = ui.label("0 MW").classes("text-lg font-bold text-orange-300")
                kpi_power_cons = ui.label("Conso est. : ~0 MW").classes("text-xs text-gray-400")

        kpi_machines = kpi_card("Bâtiments (restants / total)", "0 / 0")

        with ui.card().classes("sat-card px-4 py-2 min-w-[175px] flex-1"):
            ui.label("Somersloops (utilisés / budget)").classes("text-xs text-gray-400")
            kpi_somersloops = ui.label("0 / 0").classes("text-lg font-bold text-purple-300")
            kpi_somersloops_sub = ui.label("Aucune amplification").classes("text-xs text-gray-400")

        kpi_sink = kpi_card("AWESOME Sink", "0 pts/min")

    return KpiWidgets(
        obj=kpi_obj,
        power=kpi_power,
        power_cons=kpi_power_cons,
        machines=kpi_machines,
        somersloops=kpi_somersloops,
        somersloops_sub=kpi_somersloops_sub,
        sink=kpi_sink,
    )