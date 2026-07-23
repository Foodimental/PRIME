import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modules.printer_3d import (
    Printer3D, MODULE, INITIAL_CATALOG, FALLBACK_ORDER, SHORT_NAMES, dish_name_legend,
    TEMP_SETPOINT, VISCOSITY_OPTIMAL, MIN_NOZZLE_EFFICIENCY,
    CONTINGENCY_EFFICIENCY_THRESHOLD, CONTINGENCY_YIELD,
)

# The tests below use two real dishes from the catalog (derived from the
# reference meal plan, see INITIAL_CATALOG) as stand-ins for the synthetic
# "puree"/"steak" dishes that existed before: FALLBACK_ORDER[0]
# (pear_compote_with_cinnamon, the cheapest/simplest, viscosity_min=0.15 -
# the whole catalog's minimum) and "cheese_burger" (the most demanding,
# complexity=0.64 and viscosity_min=0.65, both the catalog's highest).
SIMPLE = FALLBACK_ORDER[0]
COMPLEX = "cheese_burger"
from src.modules.bioink_processing import BioinkProcessing
from src.modules.bioink_blend import BioinkBlend
from src.modules.cupriavidus_fermenter import CupriavidusFermenter
from src.modules.fusarium_fermenter import FusariumFermenter


class _StubProcessing:
    def __init__(self, viscosity=VISCOSITY_OPTIMAL):
        self.viscosity = viscosity


def _state(bioink=10000.0, power=100000.0, cabin_temp=23.0):
    return {
        "modules": {
            "Final_Bioink_Store": {"properties": {"currentLevel": bioink}},
            "General_Power_Store": {"properties": {"currentLevel": power}},
            "Crew_Quarters_Environment": {"properties": {"temperature": cabin_temp}},
        }
    }


def _harvest_state(food=0.0):
    return {
        "modules": {
            MODULE: {
                "producers": [{"type": "Food", "rates": {"actualFlowRates": [food]}}],
            },
        }
    }


# --- geometric fidelity (unit, no server) ---

def test_fidelity_is_maximal_at_optimal_viscosity_fresh_nozzle_and_temp():
    imp = Printer3D(_StubProcessing())
    dish = INITIAL_CATALOG[SIMPLE]  # minimal complexity, doesn't amplify error
    fidelity = imp._calculate_fidelity(dish, VISCOSITY_OPTIMAL)
    assert fidelity == pytest.approx(1.0, abs=1e-6)


def test_fidelity_drops_when_viscosity_far_from_optimal():
    imp = Printer3D(_StubProcessing())
    dish = INITIAL_CATALOG[COMPLEX]
    optimal_fidelity = imp._calculate_fidelity(dish, VISCOSITY_OPTIMAL)
    bad_fidelity = imp._calculate_fidelity(dish, 0.0)
    assert bad_fidelity < optimal_fidelity


def test_complex_dishes_are_hit_harder_by_viscosity_error_than_simple_ones():
    imp = Printer3D(_StubProcessing())
    bad_viscosity = VISCOSITY_OPTIMAL - 0.3
    complex_fidelity = imp._calculate_fidelity(INITIAL_CATALOG[COMPLEX], bad_viscosity)
    simple_fidelity = imp._calculate_fidelity(INITIAL_CATALOG[SIMPLE], bad_viscosity)
    assert complex_fidelity < simple_fidelity


def test_degraded_nozzle_reduces_fidelity():
    imp = Printer3D(_StubProcessing())
    dish = INITIAL_CATALOG[SIMPLE]
    new_nozzle_fidelity = imp._calculate_fidelity(dish, VISCOSITY_OPTIMAL)
    imp.nozzle_efficiency = 0.5
    worn_nozzle_fidelity = imp._calculate_fidelity(dish, VISCOSITY_OPTIMAL)
    assert worn_nozzle_fidelity < new_nozzle_fidelity


def test_temperature_away_from_setpoint_reduces_fidelity():
    imp = Printer3D(_StubProcessing())
    dish = INITIAL_CATALOG[SIMPLE]
    imp.temperature = TEMP_SETPOINT
    optimal_fidelity = imp._calculate_fidelity(dish, VISCOSITY_OPTIMAL)
    imp.temperature = TEMP_SETPOINT - 30.0
    cold_fidelity = imp._calculate_fidelity(dish, VISCOSITY_OPTIMAL)
    assert cold_fidelity < optimal_fidelity


# --- nozzle degradation / maintenance ---

def test_degrade_nozzle_reduces_efficiency_more_for_complex_dishes():
    imp_simple = Printer3D(_StubProcessing())
    imp_simple._degrade_nozzle(INITIAL_CATALOG[SIMPLE])

    imp_complex = Printer3D(_StubProcessing())
    imp_complex._degrade_nozzle(INITIAL_CATALOG[COMPLEX])

    assert imp_complex.nozzle_efficiency < imp_simple.nozzle_efficiency


def test_maintain_nozzle_restores_to_full():
    imp = Printer3D(_StubProcessing())
    imp.nozzle_efficiency = 0.3
    imp.ticks_since_maintenance = 50
    imp.maintain_nozzle()
    assert imp.nozzle_efficiency == 1.0


def test_needs_maintenance_true_when_ticks_exceed_threshold():
    imp = Printer3D(_StubProcessing(), max_ticks_without_maintenance=10)
    imp.ticks_since_maintenance = 10
    assert imp.needs_maintenance() is True


def test_needs_maintenance_false_when_below_threshold():
    imp = Printer3D(_StubProcessing(), max_ticks_without_maintenance=10)
    imp.ticks_since_maintenance = 5
    assert imp.needs_maintenance() is False


def test_needs_maintenance_false_without_threshold_configured():
    # Without max_ticks_without_maintenance, the nozzle only ever degrades
    # and there's no automatic trigger - exactly the bug that caused
    # permanent contingency before this mechanism was added.
    imp = Printer3D(_StubProcessing())
    imp.ticks_since_maintenance = 10000
    assert imp.needs_maintenance() is False


def test_auto_maintenance_restores_nozzle_during_apply(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing(), auto_maintenance=True, max_ticks_without_maintenance=5)
    imp.nozzle_efficiency = 0.2
    imp.ticks_since_maintenance = 5
    imp.apply(sim_id=1, state=_state())
    # maintain_nozzle() fires at 100% at the start of apply(), but if that
    # same tick also completes a dish (e.g. a 1-tick dish) the nozzle
    # already degrades a bit again afterward - hence checking "restored"
    # rather than exactly 1.0.
    assert imp.nozzle_efficiency > 0.9
    assert imp.ticks_since_maintenance <= 1


# --- nozzle jam (pure Python fault, no BioSim connector) ---

def test_trigger_nozzle_jam_drops_efficiency_instantly():
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam()
    assert imp.nozzle_efficiency < CONTINGENCY_EFFICIENCY_THRESHOLD


def test_trigger_nozzle_jam_respects_minimum_floor():
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam(target_efficiency=0.0)
    assert imp.nozzle_efficiency == MIN_NOZZLE_EFFICIENCY


def test_trigger_nozzle_jam_forces_contingency_on_next_apply(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam()
    imp.apply(sim_id=1, state=_state(bioink=100.0))
    assert imp.contingency_active is True
    assert imp.printer_active is False


def test_nozzle_jam_without_duration_suspends_routine_auto_maintenance(monkeypatch):
    # Without duration, a jam must NEVER self-repair - not even via routine
    # maintenance (auto_maintenance), even though that threshold is well
    # past due. If it weren't so, routine maintenance (every <=20 ticks by
    # default) would repair any jam almost immediately regardless of
    # duration, leaving that parameter with no real effect (found live -
    # see the comment in trigger_nozzle_jam).
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing(), auto_maintenance=True, max_ticks_without_maintenance=1)
    imp.trigger_nozzle_jam()
    imp.ticks_since_maintenance = 1
    for _ in range(20):
        imp.apply(sim_id=1, state=_state())
    assert imp.nozzle_efficiency <= CONTINGENCY_EFFICIENCY_THRESHOLD


def test_nozzle_jam_with_duration_still_suspends_routine_until_it_expires(monkeypatch):
    # With duration, routine repair stays suspended meanwhile - it only
    # repairs exactly when the jam's own timer expires, never earlier (no
    # matter how overdue the routine threshold is).
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing(), auto_maintenance=True, max_ticks_without_maintenance=1)
    imp.trigger_nozzle_jam(duration=5)
    imp.ticks_since_maintenance = 1  # routine threshold already well past due
    for _ in range(4):
        imp.apply(sim_id=1, state=_state())
        assert imp.nozzle_efficiency <= CONTINGENCY_EFFICIENCY_THRESHOLD
    imp.apply(sim_id=1, state=_state())  # tick 5: the jam's own timer expires
    assert imp.nozzle_efficiency > CONTINGENCY_EFFICIENCY_THRESHOLD


def test_manual_maintain_nozzle_still_clears_an_active_jam(monkeypatch):
    # The manual path (calling maintain_nozzle() directly, bypassing
    # apply()'s automatic check) is always available, with or without
    # duration - it represents a real crew intervention, not the automatic
    # routine check.
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam()
    imp.maintain_nozzle()
    assert imp.nozzle_efficiency == 1.0
    assert imp._nozzle_jammed is False


def test_ticks_since_maintenance_keeps_advancing_while_in_contingency(monkeypatch):
    # Regression: ticks_since_maintenance used to only advance inside the
    # normal-printing branch - as soon as contingency_active became True,
    # that branch never ran, the counter froze, and needs_maintenance()
    # never became True again, leaving the printer stuck in contingency
    # forever despite auto_maintenance=True. Verified live with
    # --nozzle-jam: food_prod stayed at 0 for thousands of ticks.
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing(), auto_maintenance=False)
    imp.trigger_nozzle_jam()
    assert imp.ticks_since_maintenance == 0
    for _ in range(10):
        imp.apply(sim_id=1, state=_state())
    assert imp.contingency_active is True  # still stuck (no auto_maintenance)
    assert imp.ticks_since_maintenance == 10  # but the counter didn't freeze


def test_trigger_nozzle_jam_with_duration_starts_the_timer():
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam(duration=5)
    assert imp._nozzle_jam_fault.active is True
    assert imp._nozzle_jam_fault.ticks_remaining == 5


def test_trigger_nozzle_jam_without_duration_does_not_start_timer():
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam()
    assert imp._nozzle_jam_fault.active is False


def test_nozzle_jam_with_duration_self_repairs_without_auto_maintenance(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    # auto_maintenance=False on purpose: the duration-based repair must be
    # independent of the routine maintenance mechanism.
    imp = Printer3D(_StubProcessing(), auto_maintenance=False)
    imp.trigger_nozzle_jam(duration=3)
    for _ in range(2):
        imp.apply(sim_id=1, state=_state())
        assert imp.nozzle_efficiency <= CONTINGENCY_EFFICIENCY_THRESHOLD
    imp.apply(sim_id=1, state=_state())  # tick 3: the timer expires, it repairs
    assert imp.nozzle_efficiency > CONTINGENCY_EFFICIENCY_THRESHOLD
    assert imp._nozzle_jam_fault.active is False


def test_columns_report_jam_fault_state():
    imp = Printer3D(_StubProcessing())
    assert imp.columns()["jam"] is False
    imp.trigger_nozzle_jam(duration=5)
    assert imp.columns()["jam"] is True


# --- dish selection / degradation ---

def test_select_dish_keeps_candidate_when_viable():
    imp = Printer3D(_StubProcessing())
    name = imp._select_dish(COMPLEX, bioink_available=10000.0, viscosity=VISCOSITY_OPTIMAL)
    assert name == COMPLEX


def test_select_dish_degrades_to_fallback_when_bioink_insufficient():
    # patience_ticks=0: isolates the degradation logic itself from patience
    # (see the dedicated tests below) - with default patience, this first
    # call would wait instead of degrading immediately.
    imp = Printer3D(_StubProcessing(), patience_ticks=0)
    name = imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)
    assert name == SIMPLE


def test_select_dish_degrades_when_viscosity_too_low():
    imp = Printer3D(_StubProcessing(), patience_ticks=0)
    # 0.20 is below every catalog dish's viscosity_min except SIMPLE's (0.15)
    name = imp._select_dish(COMPLEX, bioink_available=10000.0, viscosity=0.20)
    assert name == SIMPLE


def test_select_dish_returns_none_when_nothing_viable():
    imp = Printer3D(_StubProcessing())
    name = imp._select_dish(COMPLEX, bioink_available=0.1, viscosity=VISCOSITY_OPTIMAL)
    assert name is None


# --- bounded patience before degrading (see PATIENCE_TICKS) ---

def test_select_dish_waits_instead_of_degrading_within_patience():
    imp = Printer3D(_StubProcessing(), patience_ticks=3)
    # COMPLEX isn't viable (needs 5.03kg), but SIMPLE is (fallback, 0.12kg) -
    # with patience, the first `patience_ticks` calls should wait (None),
    # not degrade.
    for _ in range(3):
        name = imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)
        assert name is None


def test_select_dish_degrades_after_patience_exhausted():
    imp = Printer3D(_StubProcessing(), patience_ticks=3)
    for _ in range(3):
        imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)
    name = imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)
    assert name == SIMPLE


def test_select_dish_patience_resets_once_candidate_becomes_viable():
    imp = Printer3D(_StubProcessing(), patience_ticks=3)
    imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)  # spends 1 patience tick
    # COMPLEX needs viscosity_min=0.65 (VISCOSITY_OPTIMAL=0.70 already
    # clears it, but we force a value clearly above it so it's not on the edge)
    imp._select_dish(COMPLEX, bioink_available=10000.0, viscosity=0.9)  # now it's viable
    # patience reset - a new streak of insufficiency must wait 3 full
    # ticks again, not continue where it left off
    for _ in range(3):
        name = imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)
        assert name is None
    name = imp._select_dish(COMPLEX, bioink_available=3.5, viscosity=VISCOSITY_OPTIMAL)
    assert name == SIMPLE


def test_select_dish_no_patience_wasted_when_nothing_viable_at_all():
    # If not even the cheapest fallback is viable, there's no point
    # "waiting" with patience - it should return None immediately, same as
    # with patience_ticks=0.
    imp = Printer3D(_StubProcessing(), patience_ticks=5)
    name = imp._select_dish(COMPLEX, bioink_available=0.1, viscosity=VISCOSITY_OPTIMAL)
    assert name is None


# --- printing state machine (via apply(), no server) ---

def test_pauses_when_no_dish_fits_available_biotinta(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.apply(sim_id=1, state=_state(bioink=0.1))
    assert imp.printer_active is False
    assert imp.current_dish is None


def test_starts_printing_when_biotinta_available(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    imp.apply(sim_id=1, state=_state())
    assert imp.printer_active is True
    assert imp.current_dish is not None


def test_completes_dish_after_its_full_ticks_and_advances_menu(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    menu_index_before = imp.menu_index
    imp.apply(sim_id=1, state=_state())  # tick 1/3: starts and already counts down one tick
    dish = imp.catalog[imp.current_dish]
    # ticks 2..(ticks-1): still in progress; the last tick (number `ticks`)
    # is the one that completes it, hence the loop stops two ticks short of the end.
    for _ in range(dish.ticks - 2):
        imp.apply(sim_id=1, state=_state())
        assert imp.current_dish is not None
    imp.apply(sim_id=1, state=_state())  # tick `ticks`/`ticks`: completes the dish
    assert imp.current_dish is None
    assert imp.dishes_produced + imp.dishes_rejected == 1
    assert imp.menu_index == menu_index_before + 1


# --- prod/reject window (since the last report, see reset_window) ---

def test_columns_prod_reflects_window_not_cumulative_total(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.dishes_produced == 1
    assert imp.columns()["prod"] == 1  # window == cumulative before the first reset

    imp.reset_window()
    assert imp.columns()["prod"] == 0
    assert imp.dishes_produced == 1  # the real cumulative total is untouched


def test_columns_prod_tot_stays_cumulative_across_reset_window(monkeypatch):
    # prod_tot/reject_tot are the version of prod/reject WITHOUT a window -
    # meant for the HTML report (with a large --print-every, the windowed
    # version looks like "almost nothing" in every sample instead of a
    # real growing trend).
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.columns()["prod_tot"] == 1

    imp.reset_window()
    assert imp.columns()["prod_tot"] == 1  # unlike "prod", this doesn't reset
    assert imp.columns()["reject_tot"] == 0


def test_reset_window_does_not_affect_fidelity_average(monkeypatch):
    # dishes_produced/dishes_rejected (real cumulative total) still need to
    # stay intact for accumulated_fidelity's incremental average in
    # _finalize_dish - reset_window should only touch the _window counters.
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    fidelity_before = imp.accumulated_fidelity
    imp.reset_window()
    assert imp.accumulated_fidelity == fidelity_before
    assert imp.dishes_produced == 1


def test_window_dish_summary_breaks_down_by_dish_name(monkeypatch):
    # Not just HOW MANY dishes (dishes_produced_window) but WHICH ONES - the
    # column table can't show this (variable number of types), so it's
    # printed as separate text, see simulation.py.
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.window_dish_summary() == "TerNoo x1"


def test_window_dish_summary_empty_string_when_nothing_served():
    imp = Printer3D(_StubProcessing())
    assert imp.window_dish_summary() == ""


def test_columns_dish_shows_window_summary_not_instantaneous_snapshot(monkeypatch):
    # "dish" used to be self.current_dish (an instantaneous snapshot,
    # almost always "-" between dishes with a large --print-every) - now
    # it's the same breakdown as window_dish_summary().
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.columns()["dish"] == "TerNoo x1"


def test_columns_dish_shows_placeholder_when_nothing_produced():
    imp = Printer3D(_StubProcessing())
    assert imp.columns()["dish"] == "(none)"


def test_reset_window_clears_menu_served_window(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.menu_index = 4
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.window_dish_summary() != ""
    imp.reset_window()
    assert imp.window_dish_summary() == ""
    assert imp._menu_served == {"teriyaki_noodles_with_beef_and_mushrooms": 1}  # the real cumulative total is untouched


def test_rejected_dish_forces_fallback_retry_without_advancing_menu(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    # 0.20 still passes SIMPLE's selection filter (viscosity_min=0.15, the
    # catalog's lowest) but is far from the optimum (0.70), so the computed
    # fidelity falls well below any dish's fidelity_min - if we used
    # viscosity=0.0 it wouldn't even pass SIMPLE's selection filter and the
    # printer would simply pause without ever rejecting anything.
    imp = Printer3D(_StubProcessing(viscosity=0.20))
    menu_index_before = imp.menu_index

    # enough ticks to exhaust the default patience (8) and complete the
    # fallback (1 tick) - with plenty of margin
    for _ in range(20):
        imp.apply(sim_id=1, state=_state())
        if imp.dishes_rejected + imp.dishes_produced >= 1:
            break

    assert imp.dishes_rejected == 1
    assert imp.menu_index == menu_index_before + 1  # the menu slot was consumed only once
    # the forced fallback retry must not consume an additional menu slot
    assert imp._forced_next_dish == SIMPLE or imp.current_dish == SIMPLE


def test_contingency_mode_when_nozzle_critically_degraded(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.nozzle_efficiency = CONTINGENCY_EFFICIENCY_THRESHOLD - 0.01
    imp.apply(sim_id=1, state=_state(bioink=100.0))
    assert imp.contingency_active is True
    assert imp.printer_active is False
    assert imp.total_contingency_bioink > 0


def test_no_contingency_with_healthy_nozzle(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.apply(sim_id=1, state=_state())
    assert imp.contingency_active is False


# --- catalog / transmission from Earth ---

def test_short_names_cover_the_whole_catalog_with_no_duplicates():
    # Invariant of the SHORT_NAMES dict fixed by hand: every dish in the
    # real catalog has a short name, and no two dishes share the same one
    # (the one real collision generated, the 3 "fruit_mix_..." dishes, was
    # resolved by hand - this catches whether a future catalog change
    # reintroduces it or creates a new unresolved one).
    assert set(SHORT_NAMES.keys()) == set(INITIAL_CATALOG.keys())
    assert len(set(SHORT_NAMES.values())) == len(SHORT_NAMES)


def test_dish_name_legend_maps_every_short_name_to_a_readable_name():
    legend = dish_name_legend()
    assert set(legend.keys()) == set(SHORT_NAMES.values())
    assert legend["CheBur"] == "Cheese burger"
    assert legend[SHORT_NAMES["pear_compote_with_cinnamon"]] == "Pear compote with cinnamon"


def test_earth_transmission_adds_new_dish_to_catalog():
    imp = Printer3D(_StubProcessing())
    imp.earth_transmission("soup", ticks=3, bioink=6.0, calories=300.0,
                            viscosity_min=0.4, complexity=0.3, fidelity_min=0.5)
    assert "soup" in imp.catalog
    assert imp.catalog["soup"].calories == 300.0


# --- derived metrics ---

def test_menu_diversity_counts_distinct_dishes_served(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp._menu_served = {SIMPLE: 3, COMPLEX: 1}
    assert imp.menu_diversity() == 2


def test_crew_acceptability_combines_diversity_and_fidelity():
    imp = Printer3D(_StubProcessing())
    imp._menu_served = {name: 1 for name in imp.catalog}  # full diversity
    imp.accumulated_fidelity = 1.0
    assert imp.crew_acceptability() == pytest.approx(1.0)


def test_crew_acceptability_zero_with_no_ticks_elapsed_is_not_penalized():
    # total_ticks=0 (apply() has never been called) must not divide by
    # zero or penalize - the contingency fraction is 0 by definition if
    # the printer has never run.
    imp = Printer3D(_StubProcessing())
    imp._menu_served = {name: 1 for name in imp.catalog}
    imp.accumulated_fidelity = 1.0
    assert imp.total_ticks == 0
    assert imp.crew_acceptability() == pytest.approx(1.0)


def test_crew_acceptability_penalizes_time_spent_in_contingency():
    imp = Printer3D(_StubProcessing())
    imp._menu_served = {name: 1 for name in imp.catalog}
    imp.accumulated_fidelity = 1.0
    imp.total_ticks = 100
    imp.contingency_ticks = 40  # 40% of the mission in contingency
    assert imp.crew_acceptability() == pytest.approx(0.6)


def test_crew_acceptability_drops_to_zero_when_always_in_contingency():
    imp = Printer3D(_StubProcessing())
    imp._menu_served = {name: 1 for name in imp.catalog}
    imp.accumulated_fidelity = 1.0
    imp.total_ticks = 100
    imp.contingency_ticks = 100  # the whole mission in contingency
    assert imp.crew_acceptability() == pytest.approx(0.0)


def test_contingency_and_total_ticks_advance_correctly(monkeypatch):
    monkeypatch.setattr("src.modules.printer_3d.set_flow", lambda *a, **k: None)
    imp = Printer3D(_StubProcessing())
    imp.trigger_nozzle_jam()  # no duration, doesn't self-repair
    for _ in range(10):
        imp.apply(sim_id=1, state=_state())
    assert imp.total_ticks == 10
    assert imp.contingency_ticks == 10  # stuck for all 10 ticks


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    imp = Printer3D(_StubProcessing())
    food = imp.record_result(_harvest_state(food=4.2))
    assert food == 4.2
    assert imp.total_food_produced == 4.2


# --- real integration against the BioSim server ---

def test_full_chain_f1_f2_bioink_printer_reaches_food_store(sim_id):
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(5):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    # F2 and both bioink stages have to run TOGETHER (not in separate
    # phases) so Biomasa_F2/PHB keep replenishing while they're being
    # processed - and even so, at this production pace Final_Bioink_Store
    # takes hundreds of ticks to exceed 3.0kg (the real catalog's cheapest
    # fallback, SIMPLE, only needs 0.12kg - this threshold is just a
    # comfortable margin, not a real requirement) - see the earlier
    # investigation this session.
    f2 = FusariumFermenter()
    p = BioinkProcessing()
    m = BioinkBlend(p)
    for _ in range(450):
        f2.apply(sim_id, state)
        p.apply(sim_id, state)
        m.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f2.record_result(state)
        p.record_result(state)
        m.record_result(state)

    assert state["modules"]["Final_Bioink_Store"]["properties"]["currentLevel"] > 3.0

    # patience_ticks=0: the real catalog has dishes up to 6.3kg and only 5
    # ticks of margin in this test - without this, if the menu's scheduled
    # dish isn't viable with what's accumulated, the default patience (8)
    # would leave the printer waiting without producing anything in this window.
    imp = Printer3D(p, patience_ticks=0)
    food_before = state["modules"]["Food_Store"]["properties"]["currentLevel"]

    for _ in range(5):
        imp.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        imp.record_result(state)

    food_after = state["modules"]["Food_Store"]["properties"]["currentLevel"]

    assert imp.total_food_produced > 0
    assert food_after > food_before
