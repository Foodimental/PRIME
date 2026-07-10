# src/modulos/mezcla_biotinta.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "ProcesadoBiotinta_Mezclado"

# Segunda etapa del pipeline de biotinta (ver src/modulos/procesado_biotinta.py
# para la primera): toma la fraccion in-situ ya concentrada y tratada
# termicamente (Biotinta_Insitu_Store) y la mezcla con la fraccion terrestre
# importada (Biotinta_Tierra_Store, incluye MINESA, resuministrada
# periodicamente por BioSim via resupplyFrequency/resupplyAmount nativos - ver
# XML), luego homogeneiza y desgasifica el resultado hacia
# Biotinta_Final_Store. Clase aparte de ProcesadoBiotinta (no solo una etapa
# XML distinta - ver comentario alli sobre el limite de un biomassConsumer/
# biomassProducer por Injector - sino tambien un control independiente: puede
# seguir mezclando con lo que ya haya en el buffer de Biotinta_Insitu_Store
# incluso si la etapa de centrifugado esta pausada).
#
# `calidad_biotinta` combina la viscosidad (propiedad de COMO se centrifugo
# la mezcla in-situ, solo conocida en esa etapa) con el ratio nutricional
# in-situ/tierra (propiedad de ESTA etapa) - de ahi que este modulo reciba
# una referencia a su ProcesadoBiotinta upstream y lea su .viscosidad cada
# tick, en vez de recalcularla aqui.

RATIO_INSITU_TARGET = 0.60
RATIO_TIERRA_TARGET = 1 - RATIO_INSITU_TARGET
TIERRA_CRITICAL_THRESHOLD = 50.0  # kg/food-units; por debajo, modo emergencia
EMERGENCY_RATIO_INSITU = 0.90     # en emergencia, se prioriza la fraccion in-situ sobre la terrestre escasa

MAX_MEZCLA_THROUGHPUT = 25.0     # kg mezclados / tick a maxima capacidad
POWER_PER_KG_MEZCLA = 3.0        # W / kg mezclado (mezclado + homogeneizado + desgasificado)
DEGAS_LOSS_FRACTION = 0.03       # fraccion de masa mezclada perdida al desgasificar


class MezclaBiotinta:
    """Controla ProcesadoBiotinta_Mezclado: combina Biotinta_Insitu_Store con
    Biotinta_Tierra_Store respetando el ratio objetivo (60/40), entra en modo
    emergencia (mas peso a la fraccion in-situ) si la reserva terrestre esta
    critica, homogeneiza/desgasifica hacia Biotinta_Final_Store, y deriva
    calidad_biotinta combinando la viscosidad de la etapa de centrifugado
    (ver ProcesadoBiotinta) con el ratio nutricional alcanzado."""

    NAME = "mezcla_biotinta"

    def __init__(self, procesado_biotinta):
        self.procesado_biotinta = procesado_biotinta

        self.ratio_insitu = RATIO_INSITU_TARGET
        self.ratio_tierra = RATIO_TIERRA_TARGET
        self.calidad_biotinta = 1.0
        self.emergency_mode = False

        self.total_biotinta_producida = 0.0

    def _mezclar_tierra(self, insitu_available, tierra_available, power_available, ratio_insitu_target):
        """Combina Biotinta_Insitu_Store con Biotinta_Tierra_Store (incluye
        MINESA) respetando el ratio objetivo (ajustado en emergencia);
        escala por disponibilidad y potencia. Devuelve las cantidades reales
        de cada fraccion, la potencia usada y la masa mezclada resultante."""
        blend_target = MAX_MEZCLA_THROUGHPUT
        insitu_target = blend_target * ratio_insitu_target
        tierra_target = blend_target * (1 - ratio_insitu_target)
        power_target = blend_target * POWER_PER_KG_MEZCLA

        scale = 1.0
        for available, target in (
            (insitu_available, insitu_target), (tierra_available, tierra_target),
            (power_available, power_target),
        ):
            if target > 0:
                scale = min(scale, available / target)
        scale = max(0.0, min(1.0, scale))

        insitu_actual = insitu_target * scale
        tierra_actual = tierra_target * scale
        power_actual = power_target * scale
        blended_mass = insitu_actual + tierra_actual

        return insitu_actual, tierra_actual, power_actual, blended_mass

    def _homogeneizar(self, blended_mass):
        """Desgasifica la mezcla final (perdida de volatiles); devuelve la
        masa lista para Biotinta_Final_Store."""
        return blended_mass * (1 - DEGAS_LOSS_FRACTION)

    def apply(self, sim_id, state):
        """Decide el flujo de esta etapa a partir del estado actual, lo
        envia a BioSim y actualiza ratios/calidad. Call BEFORE advance_tick
        (y despues de ProcesadoBiotinta.apply() en el mismo tick, para que
        .viscosidad ya este actualizada)."""
        insitu_available = state["modules"]["Biotinta_Insitu_Store"]["properties"]["currentLevel"]
        tierra_available = state["modules"]["Biotinta_Tierra_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]

        self.emergency_mode = tierra_available < TIERRA_CRITICAL_THRESHOLD
        ratio_insitu_target = EMERGENCY_RATIO_INSITU if self.emergency_mode else RATIO_INSITU_TARGET

        insitu_actual, tierra_actual, power_actual, blended_mass = self._mezclar_tierra(
            insitu_available, tierra_available, power_available, ratio_insitu_target)
        final_output = self._homogeneizar(blended_mass)

        if blended_mass > 0:
            self.ratio_insitu = insitu_actual / blended_mass
            self.ratio_tierra = tierra_actual / blended_mass
        nutritional_score = 1 - abs(self.ratio_insitu - RATIO_INSITU_TARGET)
        self.calidad_biotinta = 0.5 * self.procesado_biotinta.viscosidad + 0.5 * nutritional_score

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/Biomass", insitu_actual)
        set_flow(sim_id, MODULE, "consumers/Food", tierra_actual)
        set_flow(sim_id, MODULE, "producers/Food", final_output)

        return power_actual

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve la biotinta final producida."""
        biotinta_out = read_actual_flow(state, MODULE, "producers", "Food")
        self.total_biotinta_producida += biotinta_out
        return biotinta_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "insitu": self.ratio_insitu,
            "tierra": self.ratio_tierra,
            "calidad": self.calidad_biotinta,
            "biotinta": self.total_biotinta_producida,
            "emerg": self.emergency_mode,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
