import pytest

from src.biosim_client import advance_tick, read_simulation_state
from src.modulos.impresora_3d import (
    Impresora3D, MODULE, CATALOGO_INICIAL, FALLBACK_ORDER, SHORT_NAMES, dish_name_legend,
    TEMP_SETPOINT, VISCOSITY_OPTIMAL, MIN_EFICIENCIA_BOQUILLA,
    CONTINGENCY_EFFICIENCY_THRESHOLD, CONTINGENCY_YIELD,
)

# Los tests de aqui abajo usan dos platos reales del catalogo (derivado del
# plan de comidas de referencia, ver CATALOGO_INICIAL) como sustitutos de los
# "pure"/"filete" sinteticos que existian antes: FALLBACK_ORDER[0]
# (pear_compote_with_cinnamon, el mas barato/sencillo, viscosidad_min=0.15 -
# el minimo de todo el catalogo) y "cheese_burger" (el mas exigente,
# complejidad=0.64 y viscosidad_min=0.65, ambos los mas altos del catalogo).
SIMPLE = FALLBACK_ORDER[0]
COMPLEX = "cheese_burger"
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
    plato = CATALOGO_INICIAL[SIMPLE]  # complejidad minima, no amplifica error
    fidelidad = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    assert fidelidad == pytest.approx(1.0, abs=1e-6)


def test_fidelity_drops_when_viscosity_far_from_optimal():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL[COMPLEX]
    fidelidad_optima = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    fidelidad_mala = imp._calcular_fidelidad(plato, 0.0)
    assert fidelidad_mala < fidelidad_optima


def test_complex_dishes_are_hit_harder_by_viscosity_error_than_simple_ones():
    imp = Impresora3D(_StubProcesado())
    viscosidad_mala = VISCOSITY_OPTIMAL - 0.3
    fidelidad_compleja = imp._calcular_fidelidad(CATALOGO_INICIAL[COMPLEX], viscosidad_mala)
    fidelidad_simple = imp._calcular_fidelidad(CATALOGO_INICIAL[SIMPLE], viscosidad_mala)
    assert fidelidad_compleja < fidelidad_simple


def test_degraded_nozzle_reduces_fidelity():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL[SIMPLE]
    fidelidad_boquilla_nueva = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    imp.eficiencia_boquilla = 0.5
    fidelidad_boquilla_gastada = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    assert fidelidad_boquilla_gastada < fidelidad_boquilla_nueva


def test_temperature_away_from_setpoint_reduces_fidelity():
    imp = Impresora3D(_StubProcesado())
    plato = CATALOGO_INICIAL[SIMPLE]
    imp.temperatura = TEMP_SETPOINT
    fidelidad_optima = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    imp.temperatura = TEMP_SETPOINT - 30.0
    fidelidad_fria = imp._calcular_fidelidad(plato, VISCOSITY_OPTIMAL)
    assert fidelidad_fria < fidelidad_optima


# --- degradacion / mantenimiento de boquilla ---

def test_degradar_boquilla_reduces_efficiency_more_for_complex_dishes():
    imp_simple = Impresora3D(_StubProcesado())
    imp_simple._degradar_boquilla(CATALOGO_INICIAL[SIMPLE])

    imp_complejo = Impresora3D(_StubProcesado())
    imp_complejo._degradar_boquilla(CATALOGO_INICIAL[COMPLEX])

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


def test_nozzle_jam_without_duration_suspends_routine_auto_mantenimiento(monkeypatch):
    # Sin duration, un atasco NO debe repararse solo nunca - ni siquiera via
    # el mantenimiento rutinario (auto_mantenimiento), aunque ese umbral se
    # cumpla de sobra. Si no fuera asi, el mantenimiento rutinario (cada
    # <=20 ticks por defecto) repararia cualquier atasco casi de inmediato
    # sin importar duration, dejando ese parametro sin efecto real
    # (encontrado probando en vivo - ver el comentario en trigger_nozzle_jam).
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado(), auto_mantenimiento=True, max_ticks_without_mantenimiento=1)
    imp.trigger_nozzle_jam()
    imp.ticks_desde_mantenimiento = 1
    for _ in range(20):
        imp.apply(sim_id=1, state=_state())
    assert imp.eficiencia_boquilla <= CONTINGENCY_EFFICIENCY_THRESHOLD


def test_nozzle_jam_with_duration_still_suspends_routine_until_it_expires(monkeypatch):
    # Con duration, la reparacion rutinaria sigue suspendida mientras tanto -
    # solo se repara exactamente cuando expira el temporizador propio del
    # atasco, ni antes (por mucho que se cumpla el umbral rutinario).
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado(), auto_mantenimiento=True, max_ticks_without_mantenimiento=1)
    imp.trigger_nozzle_jam(duration=5)
    imp.ticks_desde_mantenimiento = 1  # umbral rutinario ya cumplido de sobra
    for _ in range(4):
        imp.apply(sim_id=1, state=_state())
        assert imp.eficiencia_boquilla <= CONTINGENCY_EFFICIENCY_THRESHOLD
    imp.apply(sim_id=1, state=_state())  # tick 5: expira el temporizador propio
    assert imp.eficiencia_boquilla > CONTINGENCY_EFFICIENCY_THRESHOLD


def test_manual_mantenimiento_boquilla_still_clears_an_active_jam(monkeypatch):
    # La via manual (llamar a mantenimiento_boquilla() directamente, sin
    # pasar por el chequeo automatico de apply()) sigue disponible siempre,
    # con o sin duration - representa una intervencion real de la
    # tripulacion, no el chequeo rutinario automatico.
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam()
    imp.mantenimiento_boquilla()
    assert imp.eficiencia_boquilla == 1.0
    assert imp._nozzle_jammed is False


def test_ticks_desde_mantenimiento_keeps_advancing_while_in_contingencia(monkeypatch):
    # Regresion: ticks_desde_mantenimiento solia subir solo dentro de la rama
    # de impresion normal - en cuanto contingencia_activa era True esa rama
    # nunca se ejecutaba, el contador se congelaba, y needs_mantenimiento()
    # no volvia a ser True nunca, dejando la impresora atascada en
    # contingencia para siempre pese a auto_mantenimiento=True. Verificado
    # en vivo con --nozzle-jam: food_prod se quedaba en 0 miles de ticks.
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado(), auto_mantenimiento=False)
    imp.trigger_nozzle_jam()
    assert imp.ticks_desde_mantenimiento == 0
    for _ in range(10):
        imp.apply(sim_id=1, state=_state())
    assert imp.contingencia_activa is True  # sigue atascada (sin auto_mantenimiento)
    assert imp.ticks_desde_mantenimiento == 10  # pero el contador no se congelo


def test_trigger_nozzle_jam_with_duration_starts_the_timer():
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam(duration=5)
    assert imp._nozzle_jam_fault.active is True
    assert imp._nozzle_jam_fault.ticks_remaining == 5


def test_trigger_nozzle_jam_without_duration_does_not_start_timer():
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam()
    assert imp._nozzle_jam_fault.active is False


def test_nozzle_jam_with_duration_self_repairs_without_auto_mantenimiento(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    # auto_mantenimiento=False a proposito: la reparacion por duration debe
    # ser independiente del mecanismo de mantenimiento rutinario.
    imp = Impresora3D(_StubProcesado(), auto_mantenimiento=False)
    imp.trigger_nozzle_jam(duration=3)
    for _ in range(2):
        imp.apply(sim_id=1, state=_state())
        assert imp.eficiencia_boquilla <= CONTINGENCY_EFFICIENCY_THRESHOLD
    imp.apply(sim_id=1, state=_state())  # tick 3: expira el timer, se repara
    assert imp.eficiencia_boquilla > CONTINGENCY_EFFICIENCY_THRESHOLD
    assert imp._nozzle_jam_fault.active is False


def test_columns_report_jam_fault_state():
    imp = Impresora3D(_StubProcesado())
    assert imp.columns()["jam"] is False
    imp.trigger_nozzle_jam(duration=5)
    assert imp.columns()["jam"] is True


# --- seleccion / degradacion de plato ---

def test_seleccionar_plato_keeps_candidate_when_viable():
    imp = Impresora3D(_StubProcesado())
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=10000.0, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == COMPLEX


def test_seleccionar_plato_degrades_to_fallback_when_biotinta_insufficient():
    # patience_ticks=0: aisla la logica de degradacion en si misma de la
    # paciencia (ver tests dedicados mas abajo) - con paciencia por defecto
    # esta primera llamada esperaria en vez de degradar de inmediato.
    imp = Impresora3D(_StubProcesado(), patience_ticks=0)
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == SIMPLE


def test_seleccionar_plato_degrades_when_viscosity_too_low():
    imp = Impresora3D(_StubProcesado(), patience_ticks=0)
    # 0.20 esta por debajo del viscosidad_min de todo el catalogo salvo SIMPLE (0.15)
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=10000.0, viscosidad=0.20)
    assert nombre == SIMPLE


def test_seleccionar_plato_returns_none_when_nothing_viable():
    imp = Impresora3D(_StubProcesado())
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=0.1, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre is None


# --- paciencia acotada antes de degradar (ver PATIENCE_TICKS) ---

def test_seleccionar_plato_waits_instead_of_degrading_within_patience():
    imp = Impresora3D(_StubProcesado(), patience_ticks=3)
    # COMPLEX no viable (necesita 5.03kg), pero SIMPLE si (fallback,
    # 0.12kg) - con paciencia, las primeras `patience_ticks` llamadas deben
    # esperar (None), no degradar.
    for _ in range(3):
        nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
        assert nombre is None


def test_seleccionar_plato_degrades_after_patience_exhausted():
    imp = Impresora3D(_StubProcesado(), patience_ticks=3)
    for _ in range(3):
        imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == SIMPLE


def test_seleccionar_plato_patience_resets_once_candidate_becomes_viable():
    imp = Impresora3D(_StubProcesado(), patience_ticks=3)
    imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)  # gasta 1 tick de paciencia
    # COMPLEX necesita viscosidad_min=0.65 (VISCOSITY_OPTIMAL=0.70 ya le alcanza,
    # pero forzamos un valor claramente por encima para que no quede al filo)
    imp._seleccionar_plato(COMPLEX, biotinta_available=10000.0, viscosidad=0.9)  # ahora si es viable
    # la paciencia se reinicio - una nueva racha de insuficiencia debe volver
    # a esperar 3 ticks completos, no continuar desde donde se quedo
    for _ in range(3):
        nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
        assert nombre is None
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=3.5, viscosidad=VISCOSITY_OPTIMAL)
    assert nombre == SIMPLE


def test_seleccionar_plato_no_patience_wasted_when_nothing_viable_at_all():
    # Si ni siquiera el fallback mas barato es viable, no tiene sentido
    # "esperar" con paciencia - debe devolver None de inmediato, igual que
    # con patience_ticks=0.
    imp = Impresora3D(_StubProcesado(), patience_ticks=5)
    nombre = imp._seleccionar_plato(COMPLEX, biotinta_available=0.1, viscosidad=VISCOSITY_OPTIMAL)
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
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    imp.apply(sim_id=1, state=_state())
    assert imp.impresora_activa is True
    assert imp.plato_en_curso is not None


def test_completes_dish_after_its_full_ticks_and_advances_menu(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    menu_index_before = imp.menu_index
    imp.apply(sim_id=1, state=_state())  # tick 1/3: arranca y ya descuenta un tick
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
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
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
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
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
    imp.menu_index = 4
    for _ in range(3):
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
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.resumen_platos_ventana() == "TerNoo x1"


def test_resumen_platos_ventana_empty_string_when_nothing_served():
    imp = Impresora3D(_StubProcesado())
    assert imp.resumen_platos_ventana() == ""


def test_columns_plato_shows_window_summary_not_instantaneous_snapshot(monkeypatch):
    # "plato" solia ser self.plato_en_curso (foto instantanea, casi siempre
    # "-" entre platos con --print-every grande) - ahora es el mismo
    # desglose que resumen_platos_ventana().
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 4  # "teriyaki_noodles_with_beef_and_mushrooms" (3 ticks)
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.columns()["plato"] == "TerNoo x1"


def test_columns_plato_shows_placeholder_when_nothing_produced():
    imp = Impresora3D(_StubProcesado())
    assert imp.columns()["plato"] == "(ninguno)"


def test_reset_ventana_clears_menu_servido_ventana(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.menu_index = 4
    for _ in range(3):
        imp.apply(sim_id=1, state=_state())
    assert imp.resumen_platos_ventana() != ""
    imp.reset_ventana()
    assert imp.resumen_platos_ventana() == ""
    assert imp._menu_servido == {"teriyaki_noodles_with_beef_and_mushrooms": 1}  # el acumulado real no se toca


def test_rejected_dish_forces_fallback_retry_without_advancing_menu(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    # 0.20 sigue pasando el filtro de seleccion de SIMPLE (viscosidad_min=0.15,
    # el mas bajo del catalogo) pero queda lejos del optimo (0.70), asi que la
    # fidelidad calculada cae muy por debajo del fidelidad_minima de cualquier
    # plato - si usasemos viscosidad=0.0 no pasaria ni el filtro de seleccion
    # de SIMPLE y la impresora simplemente se pausaria sin llegar a rechazar nada.
    imp = Impresora3D(_StubProcesado(viscosidad=0.20))
    menu_index_before = imp.menu_index

    # suficientes ticks para agotar la paciencia por defecto (8) y completar
    # el fallback (1 tick) - con margen de sobra
    for _ in range(20):
        imp.apply(sim_id=1, state=_state())
        if imp.platos_rechazados + imp.platos_producidos >= 1:
            break

    assert imp.platos_rechazados == 1
    assert imp.menu_index == menu_index_before + 1  # el hueco del menu se consumio una sola vez
    # el reintento forzado al fallback no debe consumir un hueco adicional del menu
    assert imp._plato_forzado_siguiente == SIMPLE or imp.plato_en_curso == SIMPLE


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

def test_short_names_cover_the_whole_catalog_with_no_duplicates():
    # Invariante del diccionario fijado a mano en SHORT_NAMES: todo plato del
    # catalogo real tiene un nombre corto, y no hay dos platos que compartan
    # el mismo (la unica colision real generada, los 3 "fruit_mix_...", se
    # resolvio a mano - esto detecta si un futuro cambio al catalogo la
    # reintroduce o crea una nueva sin resolver).
    assert set(SHORT_NAMES.keys()) == set(CATALOGO_INICIAL.keys())
    assert len(set(SHORT_NAMES.values())) == len(SHORT_NAMES)


def test_dish_name_legend_maps_every_short_name_to_a_readable_name():
    legend = dish_name_legend()
    assert set(legend.keys()) == set(SHORT_NAMES.values())
    assert legend["CheBur"] == "Cheese burger"
    assert legend[SHORT_NAMES["pear_compote_with_cinnamon"]] == "Pear compote with cinnamon"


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
    imp._menu_servido = {SIMPLE: 3, COMPLEX: 1}
    assert imp.diversidad_menu() == 2


def test_aceptabilidad_crew_combines_diversity_and_fidelity():
    imp = Impresora3D(_StubProcesado())
    imp._menu_servido = {name: 1 for name in imp.catalogo}  # diversidad total
    imp.fidelidad_acumulada = 1.0
    assert imp.aceptabilidad_crew() == pytest.approx(1.0)


def test_aceptabilidad_crew_zero_with_no_ticks_elapsed_is_not_penalized():
    # ticks_totales=0 (nunca se ha llamado a apply()) no debe dividir por
    # cero ni penalizar - la fraccion de contingencia es 0 por definicion
    # si la impresora nunca ha corrido.
    imp = Impresora3D(_StubProcesado())
    imp._menu_servido = {name: 1 for name in imp.catalogo}
    imp.fidelidad_acumulada = 1.0
    assert imp.ticks_totales == 0
    assert imp.aceptabilidad_crew() == pytest.approx(1.0)


def test_aceptabilidad_crew_penalizes_time_spent_in_contingencia():
    imp = Impresora3D(_StubProcesado())
    imp._menu_servido = {name: 1 for name in imp.catalogo}
    imp.fidelidad_acumulada = 1.0
    imp.ticks_totales = 100
    imp.ticks_contingencia = 40  # 40% de la mision en contingencia
    assert imp.aceptabilidad_crew() == pytest.approx(0.6)


def test_aceptabilidad_crew_drops_to_zero_when_always_in_contingencia():
    imp = Impresora3D(_StubProcesado())
    imp._menu_servido = {name: 1 for name in imp.catalogo}
    imp.fidelidad_acumulada = 1.0
    imp.ticks_totales = 100
    imp.ticks_contingencia = 100  # toda la mision en contingencia
    assert imp.aceptabilidad_crew() == pytest.approx(0.0)


def test_ticks_contingencia_and_totales_advance_correctly(monkeypatch):
    monkeypatch.setattr("src.modulos.impresora_3d.set_flow", lambda *a, **k: None)
    imp = Impresora3D(_StubProcesado())
    imp.trigger_nozzle_jam()  # sin duration, no se repara sola
    for _ in range(10):
        imp.apply(sim_id=1, state=_state())
    assert imp.ticks_totales == 10
    assert imp.ticks_contingencia == 10  # atascada las 10 ticks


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
    # tarda cientos de ticks en superar 3.0kg (el fallback mas barato del
    # catalogo real, SIMPLE, solo necesita 0.12kg - este umbral es solo un
    # margen comodo, no un requisito real) - ver la investigacion previa en
    # esta sesion.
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

    # patience_ticks=0: el catalogo real tiene platos de hasta 6.3kg y solo 5
    # ticks de margen en este test - sin esto, si el plato programado del
    # menu no es viable con lo acumulado, la paciencia por defecto (8) haria
    # que la impresora se quedase esperando sin producir nada en esta ventana.
    imp = Impresora3D(p, patience_ticks=0)
    food_before = state["modules"]["Food_Store"]["properties"]["currentLevel"]

    for _ in range(5):
        imp.apply(sim_id, state)
        advance_tick(sim_id)
        state = read_simulation_state(sim_id)
        imp.record_result(state)

    food_after = state["modules"]["Food_Store"]["properties"]["currentLevel"]

    assert imp.total_food_producido > 0
    assert food_after > food_before
