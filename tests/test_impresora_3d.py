import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modulos.impresora_3d import (
    Impresora3D, MODULE, CATALOGO_INICIAL,
    TEMP_SETPOINT, VISCOSITY_OPTIMAL, MIN_EFICIENCIA_BOQUILLA,
    CONTINGENCY_EFFICIENCY_THRESHOLD, CONTINGENCY_YIELD,
)
from src.modulos.procesado_biotinta import ProcesadoBiotinta
from src.modulos.mezcla_biotinta import MezclaBiotinta
from src.modulos.cupriavidus_fermenter import CupriavidusFermenter
from src.modulos.fusarium_fermenter import FusariumFermenter


class _StubProcesado:
    def __init__(self, viscosidad=VISCOSITY_OPTIMAL):
        self.viscosidad = viscosidad


def _state(biotinta=10000.0, power=100000.0, cabin_temp=23.0):
    return {
        "modules": {
            "Biotinta_Final_Store": {"properties": {"currentLevel": biotinta}},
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


# --- fidelidad geometrica (unit, no server) ---

def test_fidelity_is_maximal_at_optimal_viscosity_fresh_nozzle_and_temp():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL["pure"]  # complejidad minima, no amplifica error
    fidelidad = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    assert fidelidad == pytest.approx(1.0, abs=1e-6)


def test_fidelity_drops_when_viscosity_far_from_optimal():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL["hamburguesa"]
    fidelidad_optima = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    fidelidad_mala = imp._calcular_fidelidad(plato, 0.0)
    assert fidelidad_mala < fidelidad_optima


def test_complex_dishes_are_hit_harder_by_viscosity_error_than_simple_ones():
    imp = Impresora3D(_StubProcesado())
    viscosidad_mala = VISCOSITY_OPTIMAL - 0.3
    fidelidad_filete = imp._calcular_fidelidad(CATALOGO_INICIAL["filete"], viscosidad_mala)
    fidelidad_pure = imp._calcular_fidelidad(CATALOGO_INICIAL["pure"], viscosidad_mala)
    assert fidelidad_filete < fidelidad_pure


def test_degraded_nozzle_reduces_fidelity():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL["pure"]
    fidelidad_boquilla_nueva = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    imp.eficiencia_boquilla = 0.5
    fidelidad_boquilla_gastada = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    assert fidelidad_boquilla_gastada < fidelidad_boquilla_nueva


def test_temperature_away_from_setpoint_reduces_fidelity():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL["pure"]
    imp.temperatura = TEMP_SETPOINT
    fidelidad_optima = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    imp.temperatura = TEMP_SETPOINT - 30.0
    fidelidad_fria = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    assert fidelidad_fria < fidelidad_optima


# --- degradacion / mantenimiento de boquilla ---

def test_degradar_boquilla_reduces_efficiency_more_for_complex_dishes():
    imp_simple = Impresora3D(_StubProcesado())
    imp_simple._degradar_boquilla(CATALOGO_INICIAL["pure"])

    imp_complejo = Impresora3D(_StubProcesado())
    imp_complejo._degradar_boquilla(CATALOGO_INICIAL["filete"])

    assert imp_complejo.eficiencia_boquilla < imp_simple.eficiencia_boquilla


def test_mantenimiento_boquilla_restores_to_full():
    imp = Impresora3D(_StubProcesado())
    imp.eficiencia_boquilla = 0.3
    imp.ticks_desde_mantenimiento = 50
    imp.mantenimiento_boquilla()
    assert imp.eficiencia_boquilla == 1.0


def test_needs_mantenimiento_true_when_ticks_exceed_threshold():
    imp = Impresora3D(_StubProcesado(), max_ticks_without_mantenimiento=10)
    imp.ticks_desde_mantenimiento = 10
    assert imp.needs_mantenimiento() is True


def test_needs_mantenimiento_false_when_below_threshold():
    imp = Impresora3D(_StubProcesado(), max_ticks_without_mantenimiento=10)
    imp.ticks_desde_mantenimiento = 5
    assert imp.needs_mantenimiento() is False


def test_needs_mantenimiento_false_without_threshold_configured():
    # Sin max_ticks_without_mantenimiento, la boquilla solo se degrada y no
    # hay ningun disparo automatico - justo el bug que provocaba contingencia
    # permanente antes de aniadir este mecanismo.
    imp = Impresora3D(_StubProcesado())
    imp.ticks_desde_mantenimiento = 10000
    assert imp.needs_mantenimiento() is False


def test_auto_mantenimiento_restores_boquilla_during_apply(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado(), auto_mantenimiento=True, max_ticks_without_mantenimiento=5)
    imp.eficiencia_boquilla = 0.2
    imp.ticks_desde_mantenimiento = 5
    imp.apply(sim_id=1, state=_state())
    # mantenimiento_boquilla() se dispara al 100% al principio del apply(),
    # pero si ese mismo tick tambien completa un plato (p.ej. un plato de 1
    # solo tick) la boquilla ya vuelve a degradarse un poco despues - por eso
    # se comprueba "restaurada" y no exactamente 1.0.
    assert imp.eficiencia_boquilla > 0.9
    assert imp.ticks_desde_mantenimiento <= 1


# --- atasco de boquilla (fallo puro Python, sin conector BioSim) ---

def test_trigger_nozzle_jam_drops_efficiency_instantly():
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam()
    assert imp.eficiencia_boquilla < CONTINGENCY_EFFICIENCY_THRESHOLD


def test_trigger_nozzle_jam_respects_minimum_floor():
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam(target_efficiency=0.0)
    assert imp.eficiencia_boquilla == MIN_EFICIENCIA_BOQUILLA


def test_trigger_nozzle_jam_forces_contingency_on_next_apply(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam()
    imp.apply(sim_id=1, state=_state(biotinta=100.0))
    assert imp.contingencia_activa is True
    assert imp.impresora_activa is False


def test_nozzle_jam_recovers_via_existing_mantenimiento(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado(), auto_mantenimiento=True, max_ticks_without_mantenimiento=1)
    imp.trigger_nozzle_jam()
    imp.ticks_desde_mantenimiento = 1
    imp.apply(sim_id=1, state=_state())
    # no bespoke repair path - it's the same auto-maintenance machinery that
    # already existed for ordinary wear
    assert imp.eficiencia_boquilla > CONTINGENCY_EFFICIENCY_THRESHOLD


# --- seleccion / degradacion de plato ---

def test_seleccionar_plato_keeps_candidate_when_viable():
    imp = Impresora3D(_StubProcesado())
    nombre = imp._seleccionar_plato("hamburguesa", biotinta_available=10000.0, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == "hamburguesa"


def test_seleccionar_plato_degrades_to_pure_when_biotinta_insufficient():
    # patience_ticks=0: aisla la logica de degradacion en si misma de la
    # paciencia (ver tests dedicados mas abajo) - con paciencia por defecto
    # esta primera llamada esperaria en vez de degradar de inmediato.
    imp = Impresora3D(_StubProcesado(), patience_ticks=0)
    nombre = imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == "pure"


def test_seleccionar_plato_degrades_when_viscosity_too_low():
    imp = Impresora3D(_StubProcesado(), patience_ticks=0)
    # 0.20 esta por debajo del viscosidad_min de todo el catalogo salvo pure (0.15)
    nombre = imp._seleccionar_plato("filete", biotinta_available=10000.0, viscosidad=0.20)
    assert nombre == "pure"


def test_seleccionar_plato_returns_none_when_nothing_viable():
    imp = Impresora3D(_StubProcesado())
    nombre = imp._seleccionar_plato("filete", biotinta_available=0.1, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre is None


# --- paciencia acotada antes de degradar (ver PATIENCE_TICKS) ---

def test_seleccionar_plato_waits_instead_of_degrading_within_patience():
    imp = Impresora3D(_StubProcesado(), patience_ticks=3)
    # filete no viable, pero pure si (fallback) - con paciencia, las
    # primeras `patience_ticks` llamadas deben esperar (None), no degradar.
    for _ in range(3):
        nombre = imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
        assert nombre is None


def test_seleccionar_plato_degrades_after_patience_exhausted():
    imp = Impresora3D(_StubProcesado(), patience_ticks=3)
    for _ in range(3):
        imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    nombre = imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == "pure"


def test_seleccionar_plato_patience_resets_once_candidate_becomes_viable():
    imp = Impresora3D(_StubProcesado(), patience_ticks=3)
    imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)  # gasta 1 tick de paciencia
    # filete necesita viscosidad_min=0.75 (VISCOSITY_OPTIMAL=0.70 no le alcanza) - 0.9 si lo deja viable
    imp._seleccionar_plato("filete", biotinta_available=10000.0, viscosidad=0.9)  # ahora si es viable
    # la paciencia se reinicio - una nueva racha de insuficiencia debe volver
    # a esperar 3 ticks completos, no continuar desde donde se quedo
    for _ in range(3):
        nombre = imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
        assert nombre is None
    nombre = imp._seleccionar_plato("filete", biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == "pure"


def test_seleccionar_plato_no_patience_wasted_when_nothing_viable_at_all():
    # Si ni siquiera el fallback mas barato es viable, no tiene sentido
    # "esperar" con paciencia - debe devolver None de inmediato, igual que
    # con patience_ticks=0.
    imp = Impresora3D(_StubProcesado(), patience_ticks=5)
    nombre = imp._seleccionar_plato("filete", biotinta_available=0.1, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre is None


# --- maquina de estados de impresion (via apply(), sin servidor) ---

def test_pauses_when_no_dish_fits_available_biotinta(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.apply(sim_id=1, state=_state(biotinta=0.1))
    assert imp.impresora_activa is False
    assert imp.plato_en_curso is None


def test_starts_printing_when_biotinta_available(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1  # "hamburguesa" (5 ticks) - MENU[0] es "barra_proteica", 1 solo tick
    imp.apply(sim_id=1, state=_state())
    assert imp.impresora_activa is True
    assert imp.plato_en_curso is not None


def test_completes_dish_after_its_full_ticks_and_advances_menu(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1  # "hamburguesa" (5 ticks)
    menu_index_before = imp.menu_index
    imp.apply(sim_id=1, state=_state())  # tick 1/5: arranca y ya descuenta un tick
    plato = imp.catalogo[imp.plato_en_curso]
    # ticks 2..(ticks-1): sigue en curso; el ultimo tick (numero `ticks`) es
    # el que lo completa, por eso el bucle para dos ticks antes del final.
    for _ in range(plato.ticks - 2):
        imp.apply(sim_id=1, state=_state())
        assert imp.plato_en_curso is not None
    imp.apply(sim_id=1, state=_state())  # tick `ticks`/`ticks`: completa el plato
    assert imp.plato_en_curso is None
    assert imp.platos_producidos + imp.platos_rechazados == 1
    assert imp.menu_index == menu_index_before + 1


# --- ventana prod/rechaz (desde el ultimo reporte, ver reset_ventana) ---

def test_columns_prod_reflects_window_not_cumulative_total(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1  # "hamburguesa" (5 ticks)
    for _ in range(5):
        imp.apply(sim_id=1, state=_state())
    assert imp.platos_producidos == 1
    assert imp.columns()["prod"] == 1  # ventana == acumulado antes del primer reset

    imp.reset_ventana()
    assert imp.columns()["prod"] == 0
    assert imp.platos_producidos == 1  # el acumulado real no se toca


def test_columns_prod_tot_stays_cumulative_across_reset_ventana(monkeypatch):
    # prod_tot/rechaz_tot son la version SIN ventana de prod/rechaz - pensada
    # para el reporte HTML (con --print-every grande, la version ventana
    # parece "casi nada" en cada muestra en vez de una tendencia creciente).
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1  # "hamburguesa" (5 ticks)
    for _ in range(5):
        imp.apply(sim_id=1, state=_state())
    assert imp.columns()["prod_tot"] == 1

    imp.reset_ventana()
    assert imp.columns()["prod_tot"] == 1  # a diferencia de "prod", no se resetea
    assert imp.columns()["rechaz_tot"] == 0


def test_reset_ventana_does_not_affect_fidelidad_average(monkeypatch):
    # platos_producidos/platos_rechazados (acumulado real) siguen
    # necesitandose intactos para el promedio incremental de
    # fidelidad_acumulada en _finalizar_plato - reset_ventana solo debe
    # tocar los contadores _ventana.
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1
    for _ in range(5):
        imp.apply(sim_id=1, state=_state())
    fidelidad_antes = imp.fidelidad_acumulada
    imp.reset_ventana()
    assert imp.fidelidad_acumulada == fidelidad_antes
    assert imp.platos_producidos == 1


def test_resumen_platos_ventana_breaks_down_by_dish_name(monkeypatch):
    # No solo CUANTOS platos (platos_producidos_ventana) sino CUALES - la
    # tabla de columnas no puede mostrar esto (numero de tipos variable), asi
    # que se imprime como texto aparte, ver simulation.py.
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1  # "hamburguesa" (5 ticks)
    for _ in range(5):
        imp.apply(sim_id=1, state=_state())
    assert imp.resumen_platos_ventana() == "hamburguesa x1"


def test_resumen_platos_ventana_empty_string_when_nothing_served():
    imp = Impresora3D(_StubProcesado())
    assert imp.resumen_platos_ventana() == ""


def test_reset_ventana_clears_menu_servido_ventana(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 1
    for _ in range(5):
        imp.apply(sim_id=1, state=_state())
    assert imp.resumen_platos_ventana() != ""
    imp.reset_ventana()
    assert imp.resumen_platos_ventana() == ""
    assert imp._menu_servido == {"hamburguesa": 1}  # el acumulado real no se toca


def test_rejected_dish_forces_pure_retry_without_advancing_menu(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    # 0.20 sigue pasando el filtro de seleccion de "pure" (viscosidad_min=0.15,
    # el mas bajo del catalogo) pero queda lejos del optimo (0.70), asi que la
    # fidelidad calculada cae muy por debajo del fidelidad_minima de cualquier
    # plato - si usasemos viscosidad=0.0 no pasaria ni el filtro de seleccion
    # de "pure" y la impresora simplemente se pausaria sin llegar a rechazar nada.
    imp = Impresora3D(_StubProcesado(viscosidad=0.20))
    menu_index_before = imp.menu_index

    for _ in range(20):  # suficientes ticks para completar el primer plato del menu (como mucho 8, filete)
        imp.apply(sim_id=1, state=_state())
        if imp.platos_rechazados + imp.platos_producidos >= 1:
            break

    assert imp.platos_rechazados == 1
    assert imp.menu_index == menu_index_before + 1  # el hueco del menu se consumio una sola vez
    # el reintento forzado a "pure" no debe consumir un hueco adicional del menu
    assert imp._plato_forzado_siguiente == "pure" or imp.plato_en_curso == "pure"


def test_contingency_mode_when_nozzle_critically_degraded(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.eficiencia_boquilla = CONTINGENCY_EFFICIENCY_THRESHOLD - 0.01
    imp.apply(sim_id=1, state=_state(biotinta=100.0))
    assert imp.contingencia_activa is True
    assert imp.impresora_activa is False
    assert imp.total_biotinta_contingencia > 0


def test_no_contingency_with_healthy_nozzle(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.apply(sim_id=1, state=_state())
    assert imp.contingencia_activa is False


# --- catalogo / transmision desde la Tierra ---

def test_transmision_tierra_adds_new_dish_to_catalog():
    imp = Impresora3D(_StubProcesado())
    imp.transmision_tierra("sopa", ticks=3, biotinta=6.0, calorias=300.0,
                            viscosidad_min=0.4, complejidad=0.3, fidelidad_minima=0.5)
    assert "sopa" in imp.catalogo
    assert imp.catalogo["sopa"].calorias == 300.0


# --- metricas derivadas ---

def test_diversidad_menu_counts_distinct_dishes_served(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp._menu_servido = {"pure": 3, "hamburguesa": 1}
    assert imp.diversidad_menu() == 2


def test_aceptabilidad_crew_combines_diversity_and_fidelity():
    imp = Impresora3D(_StubProcesado())
    imp._menu_servido = {name: 1 for name in imp.catalogo}  # diversidad total
    imp.fidelidad_acumulada = 1.0
    assert imp.aceptabilidad_crew() == pytest.approx(1.0)


# --- production metrics ---

def test_record_result_accumulates_from_actual_flows():
    imp = Impresora3D(_StubProcesado())
    food = imp.record_result(_harvest_state(food=4.2))
    assert food == 4.2
    assert imp.total_food_producido == 4.2


# --- real integration against the BioSim server ---

def test_full_chain_f1_f2_biotinta_impresora_reaches_food_store(sim_id):
    f1 = CupriavidusFermenter(ticks_per_batch=1)
    state = read_simulation_state(sim_id)
    for _ in range(5):
        f1.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f1.record_result(state)

    # F2 y las dos etapas de biotinta tienen que correr JUNTAS (no en fases
    # separadas) para que Biomasa_F2/PHB se sigan reponiendo mientras se
    # procesan - y aun asi, a este ritmo de produccion Biotinta_Final_Store
    # tarda cientos de ticks en superar el umbral del plato mas barato
    # (pure, 3.0 kg) - ver la investigacion previa en esta sesion.
    f2 = FusariumFermenter()
    p = ProcesadoBiotinta()
    m = MezclaBiotinta(p)
    for _ in range(450):
        f2.apply(sim_id, state)
        p.apply(sim_id, state)
        m.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        f2.record_result(state)
        p.record_result(state)
        m.record_result(state)

    assert state["modules"]["Biotinta_Final_Store"]["properties"]["currentLevel"] > 3.0

    imp = Impresora3D(p)
    food_before = state["modules"]["Food_Store"]["properties"]["currentLevel"]

    for _ in range(5):
        imp.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        imp.record_result(state)

    food_after = state["modules"]["Food_Store"]["properties"]["currentLevel"]

    assert imp.total_food_producido > 0
    assert food_after > food_before
