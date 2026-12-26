import json
import re
from pathlib import Path

RAW_DATA_PATH = Path("data/en-US.json")
OUT_DIR = Path("data/clean")

# Capture les paires (ItemClass, Amount), avec ou sans apostrophe finale avant le guillemet
ENTRY_RE = re.compile(
    r"ItemClass=\"[^\"]*\.([A-Za-z0-9_]+_C)'?\"\s*,\s*Amount=([0-9]+(?:\.[0-9]+)?)"
)
PRODUCED_IN_RE = re.compile(r"\"[^\"]*\.([A-Za-z0-9_]+)'?\"")

NON_MACHINES = {
    "BP_BuildGun_C",
    "FGBuildGun",
    "BP_WorkBenchComponent_C",
    "BP_WorkshopComponent_C",
    "FGBuildableAutomatedWorkBench",
}


def load_json_auto_encoding(path: Path):
    """Lit le JSON en gérant UTF-8, UTF-8 BOM et UTF-16 (fréquent sur Docs.json)."""
    raw_bytes = path.read_bytes()
    for enc in ("utf-8-sig", "utf-16", "utf-8"):
        try:
            return json.loads(raw_bytes.decode(enc))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    raise ValueError(f"Impossible de décoder {path} (UTF-8 ou UTF-16 attendu).")


def parse_entries_per_min(
    raw_str: str,
    time_sec: float,
    fluid_items: set[str],
) -> dict[str, float]:
    """Convertit mIngredients/mProduct en {item_id: débit_par_minute} (en m³/min pour les fluides)."""
    if not raw_str or time_sec <= 0:
        return {}

    factor = 60.0 / time_sec
    rates: dict[str, float] = {}
    for item_id, amount_str in ENTRY_RE.findall(raw_str):
        amount = float(amount_str)
        if item_id in fluid_items:
            amount /= 1000.0  # litres -> m³
        rates[item_id] = round(rates.get(item_id, 0.0) + amount * factor, 6)
    return rates


def extract_machines(raw_produced_in: str) -> list[str]:
    if not raw_produced_in:
        return []
    return [m for m in PRODUCED_IN_RE.findall(raw_produced_in) if m not in NON_MACHINES]


def is_alternate(recipe_id: str, name: str, full_name: str) -> bool:
    haystack = f"{recipe_id} {name} {full_name}".lower()
    return "alternate" in haystack


def write_json(path: Path, payload: dict) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def main() -> None:
    if not RAW_DATA_PATH.exists():
        raise FileNotFoundError(f"Fichier introuvable : {RAW_DATA_PATH.resolve()}")

    blocks = load_json_auto_encoding(RAW_DATA_PATH)
    if not isinstance(blocks, list):
        raise TypeError(
            "Le fichier chargé n'est pas au format en-US.json (liste de NativeClass attendue)."
        )

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    raw_items: dict[str, dict] = {}
    raw_resource_ids: set[str] = set()
    raw_recipes: list[dict] = []
    raw_generators: dict[str, dict] = {}
    raw_machines: dict[str, dict] = {}
    native_class_names: list[str] = []

    for block in blocks:
        nc = block.get("NativeClass", "")
        short_nc = nc.split(".")[-1].rstrip("'")
        native_class_names.append(short_nc)
        classes = block.get("Classes", [])

        if short_nc == "FGRecipe":
            raw_recipes.extend(classes)
            continue

        if "Generator" in short_nc:
            for obj in classes:
                cid = obj.get("ClassName")
                if cid:
                    raw_generators[cid] = {
                        "name": obj.get("mDisplayName", cid),
                        "nativeClass": short_nc,
                        "powerProductionMW": float(obj.get("mPowerProduction", 0) or 0),
                        "supplementalToPowerRatio": float(
                            obj.get("mSupplementalToPowerRatio", 0) or 0
                        ),
                        "fuel": obj.get("mFuel", []),
                    }
            continue

        if "Manufacturer" in short_nc:
            for obj in classes:
                cid = obj.get("ClassName")
                if cid:
                    raw_machines[cid] = {
                        "name": obj.get("mDisplayName", cid),
                        "nativeClass": short_nc,
                        "powerConsumptionMW": float(obj.get("mPowerConsumption", 0) or 0),
                    }
            continue

        # Tous les descripteurs d'items / ressources / biomasse / combustibles / munitions
        for obj in classes:
            cid = obj.get("ClassName")
            if cid and "mForm" in obj:
                raw_items[cid] = obj
                if short_nc == "FGResourceDescriptor":
                    raw_resource_ids.add(cid)

    fluid_items = {
        item_id
        for item_id, obj in raw_items.items()
        if obj.get("mForm") in {"RF_LIQUID", "RF_GAS"}
    }

    recipes_standard: dict[str, dict] = {}
    recipes_alternate: dict[str, dict] = {}
    recipes_packaging: dict[str, dict] = {}
    recipes_events: dict[str, dict] = {}

    used_items: set[str] = set()
    consumed_items: set[str] = set()
    produced_items: set[str] = set()

    for r in raw_recipes:
        recipe_id = r.get("ClassName", "")
        machines = extract_machines(r.get("mProducedIn", ""))
        if not machines:
            continue

        time_sec = float(r.get("mManufactoringDuration", 0) or 0)
        if time_sec <= 0:
            continue

        ingredients = parse_entries_per_min(r.get("mIngredients", ""), time_sec, fluid_items)
        products = parse_entries_per_min(r.get("mProduct", ""), time_sec, fluid_items)
        if not ingredients and not products:
            continue

        name = r.get("mDisplayName", recipe_id)
        full_name = r.get("FullName", "")
        alt = is_alternate(recipe_id, name, full_name)
        is_event = bool(r.get("mRelevantEvents", "").strip())
        is_packager = len(machines) == 1 and "Packager" in machines[0]

        cleaned = {
            "name": name,
            "machine": machines[0],
            "time": time_sec,
            "alternate": alt,
            "ingredients": ingredients,
            "products": products,
        }

        if is_event:
            recipes_events[recipe_id] = cleaned
            continue

        consumed_items.update(ingredients.keys())
        produced_items.update(products.keys())
        used_items.update(ingredients.keys())
        used_items.update(products.keys())

        if is_packager:
            recipes_packaging[recipe_id] = cleaned
        elif alt:
            recipes_alternate[recipe_id] = cleaned
        else:
            recipes_standard[recipe_id] = cleaned

    items_clean: dict[str, dict] = {}
    fuels: dict[str, dict] = {}

    for item_id, obj in raw_items.items():
        form = obj.get("mForm", "RF_SOLID").removeprefix("RF_").lower()
        energy = float(obj.get("mEnergyValue", 0) or 0)
        if item_id in fluid_items:
            energy *= 1000.0  # MJ/L -> MJ/m³

        if item_id in used_items or energy > 0 or item_id in raw_resource_ids:
            entry = {
                "name": obj.get("mDisplayName", item_id),
                "form": form,
                "energyMJ": round(energy, 6),
                "sinkPoints": float(obj.get("mResourceSinkPoints", 0) or 0),
                "radioactiveDecay": float(obj.get("mRadioactiveDecay", 0) or 0),
                "isRawResource": item_id in raw_resource_ids,
            }
            if item_id in used_items or item_id in raw_resource_ids:
                items_clean[item_id] = entry
            if energy > 0:
                fuels[item_id] = entry

    raw_resources_payload = {
        "official_resources": {
            item_id: items_clean[item_id]["name"]
            for item_id in sorted(raw_resource_ids)
            if item_id in items_clean
        },
        "never_produced_in_machine": {
            item_id: items_clean[item_id]["name"]
            for item_id in sorted(consumed_items - produced_items)
            if item_id in items_clean
        },
    }

    write_json(OUT_DIR / "recipes_standard.json", recipes_standard)
    write_json(OUT_DIR / "recipes_alternate.json", recipes_alternate)
    write_json(OUT_DIR / "recipes_packaging.json", recipes_packaging)
    write_json(OUT_DIR / "recipes_events.json", recipes_events)
    write_json(OUT_DIR / "items.json", items_clean)
    write_json(OUT_DIR / "fuels.json", fuels)
    write_json(OUT_DIR / "raw_resources.json", raw_resources_payload)
    write_json(OUT_DIR / "generators.json", raw_generators)
    write_json(OUT_DIR / "machines.json", raw_machines)

    print(f"NativeClass trouvées ({len(native_class_names)}) :", ", ".join(native_class_names))
    print(f"- recipes_standard.json  : {len(recipes_standard)} recettes")
    print(f"- recipes_alternate.json : {len(recipes_alternate)} recettes")
    print(f"- recipes_packaging.json : {len(recipes_packaging)} recettes")
    print(f"- recipes_events.json    : {len(recipes_events)} recettes (FICSMAS/events)")
    print(f"- items.json             : {len(items_clean)} items")
    print(f"- fuels.json             : {len(fuels)} carburants")
    print(f"- raw_resources.json     : {len(raw_resources_payload['official_resources'])} ressources officielles")
    print(f"- generators.json        : {len(raw_generators)} générateurs")
    print(f"- machines.json          : {len(raw_machines)} machines")


if __name__ == "__main__":
    main()