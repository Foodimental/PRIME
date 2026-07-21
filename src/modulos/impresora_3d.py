# src/modulos/impresora_3d.py
import math
from collections import namedtuple

from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Impresora3D_Injector"

# Ultima etapa de la cadena de comida: imprime la biotinta homogeneizada
# (Biotinta_Final_Store, ver src/modulos/mezcla_biotinta.py) en platos reales
# sobre Food_Store, la despensa de la tripulacion. Un unico Injector (a
# diferencia de los fermentadores/procesado de biotinta, no hay Injector de
# climatizacion aparte - la temperatura es estado Python puro).
#
# Recibe una referencia a ProcesadoBiotinta (no a MezclaBiotinta) porque
# `.viscosidad` se calcula en la etapa de centrifugado a partir del ratio
# PHB/proteina realmente incorporado - MezclaBiotinta ya sigue el mismo
# patron para su propia calidad_biotinta, ver ese modulo.

Plato = namedtuple("Plato", ["ticks", "biotinta", "calorias", "viscosidad_min", "complejidad", "fidelidad_minima"])

CATALOGO_INICIAL = {
    "filete":         Plato(ticks=8, biotinta=15.0, calorias=650.0, viscosidad_min=0.75, complejidad=0.90, fidelidad_minima=0.80),
    "hamburguesa":    Plato(ticks=5, biotinta=10.0, calorias=550.0, viscosidad_min=0.55, complejidad=0.50, fidelidad_minima=0.65),
    "nuggets":        Plato(ticks=2, biotinta=5.0,  calorias=350.0, viscosidad_min=0.35, complejidad=0.25, fidelidad_minima=0.55),
    "pure":           Plato(ticks=1, biotinta=3.0,  calorias=250.0, viscosidad_min=0.15, complejidad=0.05, fidelidad_minima=0.40),
    "barra_proteica": Plato(ticks=1, biotinta=4.0,  calorias=500.0, viscosidad_min=0.25, complejidad=0.10, fidelidad_minima=0.45),
}

# Plato mas simple primero: es el orden de degradacion cuando el candidato
# programado en el menu no es viable (biotinta insuficiente o viscosidad por
# debajo de su minimo).
FALLBACK_ORDER = ("pure", "barra_proteica")

# Cuantos ticks espera la impresora reintentando el plato programado antes
# de rendirse y degradar a FALLBACK_ORDER. Sin paciencia (0, comportamiento
# original), Biotinta_Final_Store nunca supera ~2.5kg de media porque la
# impresora se come cualquier cosa disponible en el mismo tick que llega
# (pure necesita solo 1 tick) - nuggets/hamburguesa/filete (5-15kg) casi
# nunca llegan a ser viables, y el menu se queda atascado sirviendo solo
# pure/barra_proteica (divers=2, aceptabilidad~0.59 medido en una tirada de
# 3000 ticks). Medido barriendo paciencia 0/3/8/15/30/60 ticks en esa misma
# tirada: 8 ticks ya captura casi toda la mejora (divers=4, aceptabilidad
# 0.83, food_total incluso *sube* levemente respecto a paciencia=0 porque
# los platos grandes desperdician menos boquilla por caloria que muchos
# platos pequenos) sin que el buffer se dispare (6.1kg de media); a partir
# de ~30 ticks el buffer empieza a acumularse sin control (289kg de media a
# 60 ticks) y food_total cae porque la impresora pasa demasiado tiempo
# parada esperando. 8 ticks es el punto dulce de ese barrido.
PATIENCE_TICKS = 8

# Menu rotativo de 14 soles x 3 comidas/sol = 42 huecos (desayuno, comida, cena).
MENU_14_SOLES = (
    ("barra_proteica", "hamburguesa", "pure"),
    ("nuggets", "filete", "hamburguesa"),
    ("pure", "hamburguesa", "nuggets"),
    ("barra_proteica", "nuggets", "hamburguesa"),
    ("nuggets", "hamburguesa", "pure"),
    ("pure", "filete", "hamburguesa"),
    ("barra_proteica", "hamburguesa", "nuggets"),
    ("nuggets", "pure", "hamburguesa"),
    ("pure", "hamburguesa", "filete"),
    ("barra_proteica", "nuggets", "pure"),
    ("nuggets", "hamburguesa", "hamburguesa"),
    ("pure", "nuggets", "barra_proteica"),
    ("barra_proteica", "filete", "hamburguesa"),
    ("nuggets", "hamburguesa", "pure"),
)
MENU = tuple(plato for sol in MENU_14_SOLES for plato in sol)

TEMP_SETPOINT = 60.0
TEMP_TOLERANCE = 20.0        # grados de margen antes de que factor_temperatura llegue a 0
TEMP_HEATING_POWER = 100.0   # W minimos disponibles para que el calentador mantenga el objetivo
TEMP_APPROACH_RATE = 0.08    # calentamiento hacia el objetivo mientras hay potencia (precalentado tipo cabezal real)
TEMP_COOLING_RATE = 0.05     # enfriamiento hacia la temperatura de cabina si falta potencia

VISCOSITY_OPTIMAL = 0.70
VISCOSITY_SIGMA = 0.20
COMPLEXITY_AMPLIFICATION = 2.0   # cuanto amplifican los platos complejos el error de viscosidad

NOZZLE_DEGRADATION_BASE = 0.02    # perdida de eficiencia por plato impreso a complejidad=0
MIN_EFICIENCIA_BOQUILLA = 0.10
NOZZLE_WASTE_BASE = 0.05          # perdida minima de boquilla incluso con boquilla nueva
NOZZLE_WASTE_DEGRADED_FACTOR = 0.25

CONTINGENCY_EFFICIENCY_THRESHOLD = 0.15  # boquilla practicamente inutilizable -> impresora fuera de servicio
CONTINGENCY_RATE = 5.0    # kg/tick de biotinta cruda que la tripulacion consume directamente
CONTINGENCY_YIELD = 0.6   # fraccion de esa biotinta cruda que cuenta como alimento aprovechable

POWER_ACTIVE = 300.0
POWER_IDLE = 100.0  # mantiene el calentador precalentando/sosteniendo el objetivo entre impresiones


class Impresora3D:
    """Controla Impresora3D_Injector: sigue un menu rotativo de 14 soles,
    imprime cada plato a lo largo de varios ticks consumiendo Biotinta_Final
    de forma continua y liberando el plato completo a Food_Store solo al
    terminar, calcula fidelidad geometrica tick a tick (viscosidad x
    complejidad x boquilla x temperatura), rechaza y reintenta en pure si la
    fidelidad no llega al minimo del plato, degrada la boquilla con cada
    plato impreso, y entra en modo contingencia (la tripulacion consume
    biotinta cruda directamente) si la boquilla esta demasiado degradada."""

    NAME = "impresora_3d"

    def __init__(self, procesado_biotinta, auto_mantenimiento=False, max_ticks_without_mantenimiento=None,
                 patience_ticks=PATIENCE_TICKS):
        self.procesado_biotinta = procesado_biotinta
        self.catalogo = dict(CATALOGO_INICIAL)
        self.patience_ticks = patience_ticks
        self._ticks_esperando = 0

        # --- Impresora ---
        self.eficiencia_boquilla = 1.0
        self.temperatura = TEMP_SETPOINT
        self.ticks_desde_mantenimiento = 0
        self.impresora_activa = False
        # reusable maintenance rule, same pattern as CO2Capturer/FilterCompressor:
        # if auto_mantenimiento=True, apply() runs it on its own; otherwise the
        # orchestrator can query needs_mantenimiento() and decide when. Without
        # either, eficiencia_boquilla only ever degrades and the printer is
        # permanently stuck in contingencia once it crosses the threshold.
        self.max_ticks_without_mantenimiento = max_ticks_without_mantenimiento
        self.auto_mantenimiento = auto_mantenimiento

        # --- plato actual ---
        self.plato_en_curso = None
        self.ticks_restantes_plato = 0
        self.fidelidad_plato_actual = 0.0

        # --- metricas acumuladas (desde el inicio de la mision) ---
        self.platos_producidos = 0
        self.platos_rechazados = 0
        self.calorias_totales = 0.0
        self.fidelidad_acumulada = 0.0
        self.biotinta_desperdiciada = 0.0
        self.total_food_producido = 0.0

        # --- ventana (desde el ultimo print_this_tick, ver reset_ventana) ---
        # platos_producidos/platos_rechazados de arriba son necesarios como
        # acumulado real (fidelidad_acumulada los usa para el promedio
        # incremental, ver _finalizar_plato) - con --print-every grande, ver
        # "platos totales: 340" en cada fila dice poco sobre el ritmo actual;
        # estos dos SI se reinician cada vez que simulation.py imprime una
        # fila (mismo patron que maintenance_counts para los eventos de
        # mantenimiento), y son los que aparecen en columns() como "prod"/
        # "rechaz" - cuantos platos, no cuantos en total desde el inicio.
        self.platos_producidos_ventana = 0
        self.platos_rechazados_ventana = 0
        # Desglose por tipo de plato de la ventana (cuantos "pure", cuantos
        # "nuggets"...) - platos_producidos_ventana solo dice CUANTOS, esto
        # dice CUALES; ver resumen_platos_ventana() para el texto que
        # imprime simulation.py.
        self._menu_servido_ventana = {}

        self.contingencia_activa = False
        self.total_biotinta_contingencia = 0.0

        self.menu_index = 0
        self._menu_servido = {}
        self._plato_forzado_siguiente = None
        self._acumulado_produccion_plato = 0.0

    # --- catalogo / menu ---

    def transmision_tierra(self, nombre, ticks, biotinta, calorias, viscosidad_min, complejidad, fidelidad_minima):
        """Accion externa: incorpora una receta transmitida desde la Tierra
        al catalogo local, disponible para futuros huecos del menu."""
        self.catalogo[nombre] = Plato(ticks=ticks, biotinta=biotinta, calorias=calorias,
                                       viscosidad_min=viscosidad_min, complejidad=complejidad,
                                       fidelidad_minima=fidelidad_minima)

    def _plato_apto(self, nombre, biotinta_available, viscosidad):
        plato = self.catalogo[nombre]
        return biotinta_available >= plato.biotinta and viscosidad >= plato.viscosidad_min

    def _seleccionar_plato(self, candidato_nombre, biotinta_available, viscosidad):
        """Devuelve el nombre del plato a imprimir. Si el candidato (del
        menu o una reimpresion forzada) no es viable por biotinta
        insuficiente o viscosidad por debajo de su minimo, espera hasta
        patience_ticks reintentando el mismo candidato (dejando que
        Biotinta_Final_Store acumule en vez de degradar de inmediato, ver
        PATIENCE_TICKS) antes de rendirse y degradar al plato mas simple
        disponible (pure o barra_proteica); si tampoco hay nada viable,
        devuelve None (se queda en pausa, sin gastar paciencia)."""
        if candidato_nombre in self.catalogo and self._plato_apto(candidato_nombre, biotinta_available, viscosidad):
            self._ticks_esperando = 0
            return candidato_nombre

        for fallback in FALLBACK_ORDER:
            if fallback != candidato_nombre and self._plato_apto(fallback, biotinta_available, viscosidad):
                if self._ticks_esperando < self.patience_ticks:
                    self._ticks_esperando += 1
                    return None
                self._ticks_esperando = 0
                return fallback

        return None

    # --- fidelidad / boquilla / temperatura ---

    def _calcular_fidelidad(self, plato, viscosidad):
        """Fidelidad geometrica = 4 factores multiplicados: curva gaussiana
        de viscosidad centrada en el optimo, penalizacion de complejidad que
        amplifica el error de viscosidad, degradacion de boquilla, y
        penalizacion de temperatura fuera de rango."""
        viscosity_error = abs(viscosidad - VISCOSITY_OPTIMAL)
        factor_viscosidad = math.exp(-(viscosity_error ** 2) / (2 * VISCOSITY_SIGMA ** 2))
        factor_complejidad = max(0.0, 1 - plato.complejidad * viscosity_error * COMPLEXITY_AMPLIFICATION)
        factor_boquilla = self.eficiencia_boquilla
        factor_temperatura = max(0.0, 1 - abs(self.temperatura - TEMP_SETPOINT) / TEMP_TOLERANCE)

        fidelidad = factor_viscosidad * factor_complejidad * factor_boquilla * factor_temperatura
        return max(0.0, min(1.0, fidelidad))

    def _degradar_boquilla(self, plato):
        self.eficiencia_boquilla = max(MIN_EFICIENCIA_BOQUILLA,
                                        self.eficiencia_boquilla - NOZZLE_DEGRADATION_BASE * (1 + plato.complejidad))

    def mantenimiento_boquilla(self):
        """Accion de tripulacion: restaura la boquilla al 100%."""
        self.eficiencia_boquilla = 1.0
        self.ticks_desde_mantenimiento = 0

    def trigger_nozzle_jam(self, target_efficiency=0.12):
        """Fuerza un atasco de boquilla: caida INSTANTANEA de eficiencia
        (a diferencia del desgaste gradual por plato de _degradar_boquilla)
        - simula un atasco mecanico puntual en vez de desgaste acumulado.
        0.12 por defecto queda justo por debajo de
        CONTINGENCY_EFFICIENCY_THRESHOLD (0.15), asi que fuerza el modo
        contingencia inmediatamente. Solo se recupera via
        mantenimiento_boquilla() (automatico si auto_mantenimiento=True,
        como ya activa simulation.py por defecto) - no hay ventana de
        tiempo que expire sola."""
        self.eficiencia_boquilla = max(MIN_EFICIENCIA_BOQUILLA, target_efficiency)

    def needs_mantenimiento(self):
        """True if, per max_ticks_without_mantenimiento, la boquilla deberia
        mantenerse ahora. Usable both with auto_mantenimiento=True (apply()
        lo consulta solo) and querying it yourself to decide cuando
        mantenerla (p.ej. solo si hay tripulacion libre ese tick)."""
        return (self.max_ticks_without_mantenimiento is not None
                and self.ticks_desde_mantenimiento >= self.max_ticks_without_mantenimiento)

    def _update_temperature(self, cabin_temp, power_available):
        """El calentador se mantiene precalentado de forma continua (como en
        un cabezal de impresora real) mientras haya potencia disponible,
        independientemente de si se esta imprimiendo o no ese tick - a este
        ritmo de produccion los platos duran 1-2 ticks y estan muy
        espaciados, asi que atar el calentamiento a impresora_activa nunca
        le daria tiempo a alcanzar el objetivo."""
        if power_available >= TEMP_HEATING_POWER:
            self.temperatura += (TEMP_SETPOINT - self.temperatura) * TEMP_APPROACH_RATE
        else:
            self.temperatura += (cabin_temp - self.temperatura) * TEMP_COOLING_RATE

    # --- ciclo de vida del plato ---

    def _finalizar_plato(self, plato):
        """Se llama cuando ticks_restantes_plato llega a 0: evalua fidelidad
        final, acepta o rechaza el plato, actualiza metricas y deja la
        impresora lista para el siguiente. Devuelve la masa a enviar a
        Food_Store (0 si se rechaza)."""
        fidelidad = self.fidelidad_plato_actual
        n = self.platos_producidos + self.platos_rechazados
        self.fidelidad_acumulada = (self.fidelidad_acumulada * n + fidelidad) / (n + 1)

        if fidelidad >= plato.fidelidad_minima:
            self.platos_producidos += 1
            self.platos_producidos_ventana += 1
            self.calorias_totales += plato.calorias
            self._menu_servido[self.plato_en_curso] = self._menu_servido.get(self.plato_en_curso, 0) + 1
            self._menu_servido_ventana[self.plato_en_curso] = self._menu_servido_ventana.get(self.plato_en_curso, 0) + 1
            output = self._acumulado_produccion_plato
        else:
            # Rechazado: la masa ya "impresa" de este intento se pierde, y se
            # reintenta inmediatamente en modo pure la siguiente vez que la
            # impresora este libre (sin consumir un hueco nuevo del menu).
            self.platos_rechazados += 1
            self.platos_rechazados_ventana += 1
            self.biotinta_desperdiciada += self._acumulado_produccion_plato
            output = 0.0
            self._plato_forzado_siguiente = "pure"

        self._degradar_boquilla(plato)

        self.plato_en_curso = None
        self.ticks_restantes_plato = 0
        self._acumulado_produccion_plato = 0.0

        return output

    def apply(self, sim_id, state):
        """Decide el flujo de este tick a partir del estado actual, lo envia
        a BioSim y avanza la maquina de estados de impresion. Call BEFORE
        advance_tick (y despues de ProcesadoBiotinta.apply() en el mismo
        tick, para leer .viscosidad ya actualizada)."""
        if self.auto_mantenimiento and self.needs_mantenimiento():
            self.mantenimiento_boquilla()

        biotinta_available = state["modules"]["Biotinta_Final_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        cabin_temp = state["modules"]["Crew_Quarters_Environment"]["properties"]["temperature"]
        viscosidad = self.procesado_biotinta.viscosidad

        self._update_temperature(cabin_temp, power_available)

        self.contingencia_activa = self.eficiencia_boquilla <= CONTINGENCY_EFFICIENCY_THRESHOLD

        biotinta_actual = 0.0
        food_output = 0.0

        if self.contingencia_activa:
            self.impresora_activa = False
            self.plato_en_curso = None
            self.ticks_restantes_plato = 0
            biotinta_actual = min(biotinta_available, CONTINGENCY_RATE)
            food_output = biotinta_actual * CONTINGENCY_YIELD
            self.total_biotinta_contingencia += biotinta_actual
        else:
            if self.plato_en_curso is None:
                if self._plato_forzado_siguiente is not None:
                    candidato_nombre = self._plato_forzado_siguiente
                    self._plato_forzado_siguiente = None
                    avanzar_menu = False
                else:
                    candidato_nombre = MENU[self.menu_index % len(MENU)]
                    avanzar_menu = True

                nombre = self._seleccionar_plato(candidato_nombre, biotinta_available, viscosidad)
                if nombre is not None:
                    self.plato_en_curso = nombre
                    self.ticks_restantes_plato = self.catalogo[nombre].ticks
                    self._acumulado_produccion_plato = 0.0
                    if avanzar_menu:
                        self.menu_index += 1

            self.impresora_activa = self.plato_en_curso is not None

            if self.plato_en_curso is not None:
                plato = self.catalogo[self.plato_en_curso]
                biotinta_actual = min(plato.biotinta / plato.ticks, biotinta_available)

                self.fidelidad_plato_actual = self._calcular_fidelidad(plato, viscosidad)

                waste_fraction = NOZZLE_WASTE_BASE + (1 - self.eficiencia_boquilla) * NOZZLE_WASTE_DEGRADED_FACTOR
                produced_this_tick = biotinta_actual * (1 - waste_fraction)
                self.biotinta_desperdiciada += biotinta_actual * waste_fraction
                self._acumulado_produccion_plato += produced_this_tick

                self.ticks_restantes_plato -= 1
                self.ticks_desde_mantenimiento += 1

                if self.ticks_restantes_plato <= 0:
                    food_output = self._finalizar_plato(plato)

        power_actual = POWER_ACTIVE if self.impresora_activa else POWER_IDLE

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/Biomass", biotinta_actual)
        # Biotinta_Final_Store es Biomass (ver mezcla_biotinta.py), pero este
        # modulo convierte esa masa en Food real - conversion de tipo que
        # ResourceMover no puede hacer en un solo paso (ver comentario en el
        # XML). El foodProducer real (Food_Store) empareja con este
        # foodConsumer dummy (Impresora3D_Output_Input_Store, near-infinito)
        # fijado al mismo food_output, para que BioSim empuje exactamente lo
        # que la logica de impresion calculo.
        set_flow(sim_id, MODULE, "consumers/Food", food_output)
        set_flow(sim_id, MODULE, "producers/Food", food_output)

        return power_actual

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve la masa de comida realmente
        entregada a Food_Store."""
        food_out = read_actual_flow(state, MODULE, "producers", "Food")
        self.total_food_producido += food_out
        return food_out

    # --- metricas derivadas para el resumen de mision ---

    def diversidad_menu(self):
        return len(self._menu_servido)

    def aceptabilidad_crew(self):
        diversidad_norm = self.diversidad_menu() / len(self.catalogo) if self.catalogo else 0.0
        return 0.5 * diversidad_norm + 0.5 * self.fidelidad_acumulada

    def reset_ventana(self):
        """Reinicia platos_producidos_ventana/platos_rechazados_ventana/
        _menu_servido_ventana - llamar justo despues de imprimir una fila
        (mismo patron que maintenance_counts en simulation.py), para que la
        siguiente fila muestre solo lo ocurrido desde ese punto, no el
        acumulado desde el inicio de la mision."""
        self.platos_producidos_ventana = 0
        self.platos_rechazados_ventana = 0
        self._menu_servido_ventana = {}

    def resumen_platos_ventana(self):
        """Texto legible de que platos (y cuantos de cada uno) se han
        servido con exito desde el ultimo reset_ventana() - p.ej.
        'pure x241, nuggets x15'. Cadena vacia si no se ha completado
        ningun plato en la ventana. Para simulation.py: platos_producidos_
        ventana en columns() ya dice CUANTOS platos en total, pero no CUALES
        - este desglose es lo que se pidio ver en vez de/ademas de eso."""
        return ", ".join(f"{nombre} x{cuenta}" for nombre, cuenta in self._menu_servido_ventana.items())

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side. prod/rechaz son
        la ventana desde el ultimo reporte (ver reset_ventana), no el
        acumulado de toda la mision - con --print-every grande, "340 platos
        en total" dice poco sobre el ritmo actual (util en consola). prod_tot/
        rechaz_tot SI son el acumulado real desde el inicio - pensados para
        el reporte HTML, donde con el muestreo espaciado la version ventana
        parece "casi nada" en vez de una tendencia creciente real."""
        return {
            "plato": self.plato_en_curso or "-",
            "fidel": self.fidelidad_plato_actual,
            "boquilla": self.eficiencia_boquilla,
            "temp": self.temperatura,
            "prod": self.platos_producidos_ventana,
            "rechaz": self.platos_rechazados_ventana,
            "prod_tot": self.platos_producidos,
            "rechaz_tot": self.platos_rechazados,
            "fidel_med": self.fidelidad_acumulada,
            "cal": self.calorias_totales,
            "divers": self.diversidad_menu(),
            "acept": self.aceptabilidad_crew(),
            "contin": self.contingencia_activa,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
