# src/modulos/higiene_grey_water.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Higiene_GreyWater_Injector"

# Compensa una limitacion real del motor de BioSim (verificada en
# CrewPerson.java, servidor real): calculateGreyWaterProduced() deriva el
# agua gris de cada tripulante SOLO de calculateCleanWaterNeeded() (fijo,
# 0.1667 L/tick/persona, independiente de la actividad), *0.5375 -> ~0.09
# L/tick/persona - unos ~1.34 L/tick para 15 tripulantes, ignorando por
# completo el agua de higiene real (ducha, lavado de manos, colada), que en
# un habitat real es la mayor fuente de agua gris. Eso deja un deficit
# estructural de ~-27 L/tick frente a lo que consumen WaterRS x8 + BiomassPS
# + los fermentadores - ya presente ANTES de anadir ningun modulo de comida
# de esta sesion (confirmado comparando con una simulacion de referencia
# solo con captador_CO2_marciano + CompresorFiltro + Fermentador_Cupriavidus).
#
# IMPORTANTE (descubierto al validar en vivo): el agua potable tiene su
# PROPIO deficit del mismo tipo. WaterRS x8 solo produce ~22 L/tick reales en
# total (su flujo esta fijo internamente, ver XML) frente a un consumo real
# de crew+OGS de ~5 L/tick (CrewPerson tambien subestima el consumo real,
# mismo motivo) - el superavit real de potable es de solo ~17 L/tick, no
# ~50-95 L/tick como sugeriria el XML. La primera version de este modulo
# sacaba el agua gris de higiene integramente del agua potable (35 L/tick,
# mayor que ese superavit entero), lo que arreglaba Grey_Water_Store pero
# volcaba el deficit a Potable_Water_Store. Por eso aqui el consumo de
# potable y la produccion de agua gris estan DESACOPLADOS: se consume solo
# una fraccion simbolica de potable (holgadamente dentro del superavit real)
# y se produce agua gris por encima de eso - no es estrictamente conservativo
# en masa, pero WaterRS tampoco lo es en este mismo proyecto (su
# potableWaterProducer no esta ligado 1:1 a lo que realmente consigue extraer
# de sus consumers), asi que sigue el mismo precedente de compensacion ya
# aceptado aqui para esta clase de limitacion del motor.

POTABLE_WATER_TARGET = 5.0        # L/tick, dentro del superavit real medido de potable (~17/tick)
HYGIENE_GREY_WATER_TARGET = 30.0  # L/tick, por encima del deficit medido de agua gris (~27/tick)
POWER_PER_TICK = 200.0  # W, bombas/calentador de los sistemas de higiene


class HigieneGreyWater:
    """Controla Higiene_GreyWater_Injector: produce agua gris de higiene de
    forma continua (no ligada 1:1 al agua potable que consume, ver modulo
    docstring) - compensa que CrewPerson (motor de BioSim) solo modela el
    agua gris del consumo de bebida, no de higiene."""

    NAME = "higiene_grey_water"

    def __init__(self, potable_target=POTABLE_WATER_TARGET, grey_target=HYGIENE_GREY_WATER_TARGET):
        self.potable_target = potable_target
        self.grey_target = grey_target

        self.total_grey_water_producida = 0.0
        self.total_potable_consumida = 0.0

        # Niveles ACTUALES de los dos stores del reciclado (no acumulados
        # como total_grey_water_producida/total_potable_consumida arriba) -
        # pedidos explicitamente para que la grafica del reporte muestre el
        # nivel real del store ademas del flujo producido/consumido, y se
        # vea el reciclado (agua gris subiendo mientras potable se mantiene
        # estable, no solo "cuanto se ha producido en total").
        self.grey_water_level = 0.0
        self.potable_water_level = 0.0

    def apply(self, sim_id, state):
        """Decide el flujo de este tick a partir del agua potable
        disponible, lo envia a BioSim. Call BEFORE advance_tick."""
        potable_available = state["modules"]["Potable_Water_Store"]["properties"]["currentLevel"]
        self.potable_water_level = potable_available
        self.grey_water_level = state["modules"]["Grey_Water_Store"]["properties"]["currentLevel"]

        scale = min(1.0, potable_available / self.potable_target) if self.potable_target > 0 else 0.0
        potable_actual = self.potable_target * max(0.0, scale)

        set_flow(sim_id, MODULE, "consumers/Power", POWER_PER_TICK)
        set_flow(sim_id, MODULE, "consumers/PotableWater", potable_actual)
        # greyWaterConsumer es puramente dummy (ver GreyWater_Higiene_Input_Store
        # en el XML) - el greyWaterProducer real es el que cierra el deficit,
        # y no esta atado al potable_actual de arriba (ver modulo docstring).
        set_flow(sim_id, MODULE, "consumers/GreyWater", self.grey_target)
        set_flow(sim_id, MODULE, "producers/GreyWater", self.grey_target)

        return self.grey_target

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve el agua gris realmente producida."""
        grey_out = read_actual_flow(state, MODULE, "producers", "GreyWater")
        potable_out = read_actual_flow(state, MODULE, "consumers", "PotableWater")
        self.total_grey_water_producida += grey_out
        self.total_potable_consumida += potable_out
        return grey_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "grey_prod": self.total_grey_water_producida,
            "potable_used": self.total_potable_consumida,
            "grey_lvl": self.grey_water_level,
            "potable_lvl": self.potable_water_level,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
