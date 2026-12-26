from __future__ import annotations

from satisfactory_calc.core.data_loader import get_machine_name, get_fluid_items
from satisfactory_calc.core.types import GameData, RecipeFilter
from satisfactory_calc.core.constants import get_machine_somersloop_slots
from satisfactory_calc.core.data_loader import get_fluid_items, get_machine_name
from satisfactory_calc.core.types import GameData, RecipeFilter


def make_recipe_activity(
    rid: str,
    r: dict,
    data: GameData,
    sloop_k: int = 0,
    sloop_slots: int = 0,
    sloop_max_clock: float = 2.5,
    lp_continuous_twin: bool = False,
) -> dict:
    """Construit une activité recette normale (sloop_k=0) ou amplifiée (1..sloop_slots)."""
    machine = r.get("machine", "")
    output_mult = 1.0 + (sloop_k / sloop_slots) if (sloop_k > 0 and sloop_slots > 0) else 1.0

    # Multiplier les sorties AVANT de soustraire les entrées
    net: dict[str, float] = {}
    for item_id, qty in r.get("products", {}).items():
        net[item_id] = net.get(item_id, 0.0) + float(qty) * output_mult
    for item_id, qty in r.get("ingredients", {}).items():
        net[item_id] = net.get(item_id, 0.0) - float(qty)

    if sloop_k == 0:
        act_id = rid
    elif lp_continuous_twin:
        act_id = f"{rid}__SLOOP"
    else:
        act_id = f"{rid}__SLOOP_{sloop_k}"

    return {
        "id": act_id,
        "base_recipe_id": rid,
        "label": r.get("name", rid),
        "machine": machine,
        "machine_name": get_machine_name(data, machine),
        "kind": "recipe",
        "net_items": net,
        "power_mw": 0.0,
        "output_mult": output_mult,
        "somersloop_slots": sloop_slots,
        "somersloops_per_machine": sloop_k,
        "max_clock": sloop_max_clock if sloop_k > 0 else 1.0,
        "sloop_cost_per_rate": (sloop_slots / sloop_max_clock) if lp_continuous_twin else 0.0,
        "min_power": r.get("minPower"),
        "max_power": r.get("maxPower"),
    }

def build_activities(data: GameData, recipe_filter: RecipeFilter | None = None) -> list[dict]:
    rf = recipe_filter or RecipeFilter()
    selected_recipes: dict[str, dict] = dict(data.recipes_standard)

    if rf.allow_alternates:
        if rf.allowed_alternates is None:
            selected_recipes.update(data.recipes_alternate)
        else:
            for rid in rf.allowed_alternates:
                if rid in data.recipes_alternate:
                    selected_recipes[rid] = data.recipes_alternate[rid]

    if rf.allow_packaging:
        selected_recipes.update(data.recipes_packaging)
    elif rf.balance_fluids and rf.allow_fluid_packaging_sink:
        # N'ajoute que le sens "Package" (fluide -> solide broyable), sans "Unpackage"
        # pour ne pas réintroduire Diluted Packaged Fuel si allow_packaging=False.
        fluid_ids = get_fluid_items(data)
        for rid, r in data.recipes_packaging.items():
            consumes_fluid = any(i in fluid_ids for i in r.get("ingredients", {}))
            produces_fluid = any(p in fluid_ids for p in r.get("products", {}))
            if consumes_fluid and not produces_fluid:
                selected_recipes[rid] = r

    activities: list[dict] = []

    for rid, r in selected_recipes.items():
        if rid in rf.excluded_recipes:
            continue
        machine = r.get("machine", "")
        if not rf.allow_converter and "converter" in machine.lower():
            continue
        if machine in rf.excluded_machines:
            continue

        slots = get_machine_somersloop_slots(machine)
        activities.append(
            make_recipe_activity(rid, r, data, sloop_k=0, sloop_slots=slots)
        )
        if rf.max_somersloops > 0 and slots > 0:
            activities.append(
                make_recipe_activity(
                    rid,
                    r,
                    data,
                    sloop_k=slots,
                    sloop_slots=slots,
                    sloop_max_clock=rf.sloop_max_clock,
                    lp_continuous_twin=True,
                )
            )

    for gen_id, spec in data.generators.items():
        if rf.allowed_generators is not None and gen_id not in rf.allowed_generators:
            continue
        power_mw = float(spec.get("powerProductionMW", 0.0) or 0.0)
        supp_ratio = float(spec.get("supplementalToPowerRatio", 0.0) or 0.0)
        if power_mw <= 0:
            continue

        for f_entry in spec.get("fuel", []):
            fuel_id = f_entry.get("mFuelClass", "")
            fuel_info = data.fuels.get(fuel_id)
            if not fuel_info or float(fuel_info.get("energyMJ", 0.0) or 0.0) <= 0:
                continue

            fuel_per_min = (power_mw * 60.0) / float(fuel_info["energyMJ"])
            net_gen: dict[str, float] = {fuel_id: -fuel_per_min}

            supp_item = f_entry.get("mSupplementalResourceClass", "").strip()
            if supp_item and supp_ratio > 0:
                net_gen[supp_item] = net_gen.get(supp_item, 0.0) - (supp_ratio * power_mw * 0.06)

            byproduct_id = f_entry.get("mByproduct", "").strip()
            byproduct_amt_raw = str(f_entry.get("mByproductAmount", "")).strip()
            if byproduct_id and byproduct_amt_raw:
                net_gen[byproduct_id] = (
                    net_gen.get(byproduct_id, 0.0) + fuel_per_min * float(byproduct_amt_raw)
                )

            activities.append(
                {
                    "id": f"{gen_id}__{fuel_id}",
                    "label": f"{spec.get('name', gen_id)} ({fuel_info.get('name', fuel_id)})",
                    "machine": gen_id,
                    "machine_name": spec.get("name", gen_id),
                    "kind": "generator",
                    "net_items": net_gen,
                    "power_mw": power_mw,
                    "base_recipe_id": f"{gen_id}__{fuel_id}",
                    "output_mult": 1.0,
                    "somersloop_slots": 0,
                    "somersloops_per_machine": 0,
                    "max_clock": 1.0,
                    "sloop_cost_per_rate": 0.0,
                }
            )

    return activities

def expand_activities_for_sloop_milp(
    all_lp_activities: list[dict],
    active_base_ids: set[str],
    sloop_candidate_base_ids: set[str],
    data: GameData,
    rf: RecipeFilter,
) -> list[dict]:
    """
    Construit la liste d'activités réduite pour la Passe 2 MILP :
    - conserve les générateurs actifs,
    - conserve la version normale (k=0) de chaque recette active ou candidate,
    - déploie tous les paliers discrets k = 1..slots (slots partiels inclus)
      pour chaque recette de `sloop_candidate_base_ids`.
    """
    all_recipes = {
        **data.recipes_standard,
        **data.recipes_alternate,
        **data.recipes_packaging,
    }
    out: list[dict] = []

    for act in all_lp_activities:
        if act["kind"] == "generator" and act["id"] in active_base_ids:
            out.append(act)

    needed_recipes = active_base_ids | sloop_candidate_base_ids
    for rid in sorted(needed_recipes):
        r = all_recipes.get(rid)
        if r is None:
            continue
        slots = get_machine_somersloop_slots(r.get("machine", ""))
        out.append(make_recipe_activity(rid, r, data, sloop_k=0, sloop_slots=slots))
        if rf.max_somersloops > 0 and slots > 0 and rid in sloop_candidate_base_ids:
            for k in range(1, slots + 1):
                out.append(
                    make_recipe_activity(
                        rid,
                        r,
                        data,
                        sloop_k=k,
                        sloop_slots=slots,
                        sloop_max_clock=rf.sloop_max_clock,
                        lp_continuous_twin=False,
                    )
                )
    return out