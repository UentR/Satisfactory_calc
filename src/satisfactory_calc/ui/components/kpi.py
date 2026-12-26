from __future__ import annotations

from dataclasses import dataclass

from nicegui import ui


@dataclass
class KpiWidgets:
    obj: ui.label
    power: ui.label
    machines: ui.label
    sink: ui.label


def kpi_card(title: str, initial: str) -> ui.label:
    with ui.card().classes("sat-card px-4 py-2 min-w-[170px] flex-1"):
        ui.label(title).classes("text-xs text-gray-400")
        val = ui.label(initial).classes("text-lg font-bold text-orange-300")
    return val


def build_kpi_row() -> KpiWidgets:
    with ui.row().classes("w-full gap-3 flex-wrap"):
        kpi_obj = kpi_card("Objectif / Statut", "—")
        kpi_power = kpi_card("Puissance produite", "0 MW")
        kpi_machines = kpi_card("Bâtiments (restants / total)", "0 / 0")
        kpi_sink = kpi_card("AWESOME Sink", "0 pts/min")
    return KpiWidgets(
        obj=kpi_obj,
        power=kpi_power,
        machines=kpi_machines,
        sink=kpi_sink,
    )