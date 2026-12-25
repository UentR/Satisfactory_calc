from satisfactory_calc.model import (
    RecipeFilter,
    load_game_data,
    solve_maximize,
    solve_maximize_rounded,
    solve_target,
)


def show(title: str, res, items: dict) -> None:
    print(f"\n=== {title} ===")
    print(f"Succès : {res.success} | Machines : {res.total_machines} | Power : {res.power_produced_mw} MW")
    if not res.success:
        print("Raison :", res.status)
        return
    print("Entrées utilisées :", {items[k]["name"]: v for k, v in res.inputs_used.items()})
    print("Sorties produites :", {items[k]["name"]: v for k, v in res.outputs_produced.items()})
    print(f"Sink points/min   : {res.sink_points_per_min}")
    print("Générateurs       :", res.generator_rates)


def main() -> None:
    data = load_game_data()

    # 1. Mode Cible fixe (ressources libres) : je veux 10 Reinforced Iron Plates + 5 Rotors + 43 MW
    res_target = solve_target(
        data=data,
        targets={"Desc_IronPlateReinforced_C": 10.0, "Desc_Rotor_C": 5.0},
        min_power_mw=43.0,
        recipe_filter=RecipeFilter(allow_alternates=False, allow_converter=False),
        minimize="resources",
    )
    show("1. MODE CIBLE FIXE (ressources libres)", res_target, data.items)

    # 2. Mode Maximisation multi-produits (coeffs utilisateur) + arrondi vérifié
    limits = {
        "Desc_OreIron_C": 120.0,
        "Desc_OreCopper_C": 60.0,
        "Desc_Coal_C": 120.0,
        "Desc_Water_C": 120.0,
    }
    cont, rounded, verif = solve_maximize_rounded(
        data=data,
        input_limits=limits,
        weights={"Desc_IronPlateReinforced_C": 2.0, "Desc_CopperSheet_C": 1.0},
        min_power_mw=43.0,
        recipe_filter=RecipeFilter(allow_alternates=True, allow_converter=False),
    )
    show("2A. MAXIMISATION COEFFS (continu, alts ON, converter OFF)", cont, data.items)
    show(f"2B. ARRONDIE & VÉRIFIÉE ({rounded})", verif, data.items)

    # 3. Mode Maximisation par AWESOME Sink Points
    res_sink = solve_maximize(
        data=data,
        input_limits=limits,
        use_sink_points=True,
        min_power_mw=43.0,
        recipe_filter=RecipeFilter(allow_alternates=True, allow_converter=False),
    )
    show("3. MAXIMISATION SINK POINTS (alts ON, converter OFF)", res_sink, data.items)


if __name__ == "__main__":
    main()