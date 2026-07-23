# src/modulos/bioink_blend.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE_INSITU = "BioinkProcessing_Blend_Insitu"
MODULE_EARTH = "BioinkProcessing_Blend_Earth"

# Segunda etapa del pipeline de bioink (ver src/modulos/bioink_processing.py
# para la primera): toma la fraccion in-situ ya concentrada y tratada
# termicamente (Insitu_Bioink_Store) y la blend con la fraccion terrestre
# importada (Earth_Bioink_Store, incluye MINESA) - un stock pre-posicionado
# cargado entero al inicio de la mision, sin resupply periodico (un envio
# Tierra-Marte no es un goteo diario/semanal, ver comentario en el XML), luego
# homogeneiza y desgasifica el resultado hacia Final_Bioink_Store. Clase
# aparte de BioinkProcessing (no solo una etapa
# XML distinta - ver comentario alli sobre el limite de un biomassConsumer/
# biomassProducer por Injector - sino tambien un control independiente: puede
# seguir mezclando con lo que ya haya en el buffer de Insitu_Bioink_Store
# incluso si la etapa de centrifugado esta pausada).
#
# DOS Injectors reales en paralelo (Mezclado_Insitu y Mezclado_Tierra), no
# uno solo: ResourceMover empareja producer<->consumer del MISMO tipo dentro
# del MISMO modulo y no puede combinar dos consumers en un producer (ver
# comentario extenso en el XML, junto a estos dos Injectors) - un unico
# Injector con dos biomassConsumer (insitu + tierra) y un biomassProducer
# solo empujaria lo recogido por UNO de los dos, no la suma. Cada Injector de
# aqui es un pass-through Biomass->Biomass genuino (mismo tipo en ambos
# lados), y ambos escriben en Final_Bioink_Store, que suma sus aportes
# igual que Food_Store ya suma FreezeDried_Food_Injector + Printer3D_Injector.
#
# `calidad_biotinta` combina la viscosity (propiedad de COMO se centrifugo
# la blend in-situ, solo conocida en esa etapa) con el ratio nutricional
# in-situ/tierra (propiedad de ESTA etapa) - de ahi que este modulo reciba
# una referencia a su BioinkProcessing upstream y lea su .viscosity cada
# tick, en vez de recalcularla aqui.

RATIO_INSITU_TARGET = 0.60
RATIO_EARTH_TARGET = 1 - RATIO_INSITU_TARGET
EARTH_CRITICAL_THRESHOLD = 50.0  # kg/food-units; por debajo, modo emergencia
EMERGENCY_RATIO_INSITU = 0.90     # en emergencia, se prioriza la fraccion in-situ sobre la terrestre escasa

MAX_BLEND_THROUGHPUT = 25.0     # kg mezclados / tick a maxima capacidad
POWER_PER_KG_BLEND = 3.0        # W / kg mezclado (mezclado + homogeneizado + desgasificado)
DEGAS_LOSS_FRACTION = 0.03       # fraccion de masa mezclada perdida al desgasificar


class BioinkBlend:
    """Controla BioinkProcessing_Blend: combina Insitu_Bioink_Store con
    Earth_Bioink_Store respetando el ratio objetivo (60/40), entra en modo
    emergencia (mas peso a la fraccion in-situ) si la reserva terrestre esta
    critica, homogeneiza/desgasifica hacia Final_Bioink_Store, y deriva
    calidad_biotinta combinando la viscosity de la etapa de centrifugado
    (ver BioinkProcessing) con el ratio nutricional alcanzado."""

    NAME = "bioink_blend"

    def __init__(self, bioink_processing):
        self.bioink_processing = bioink_processing

        self.insitu_ratio = RATIO_INSITU_TARGET
        self.earth_ratio = RATIO_EARTH_TARGET
        self.bioink_quality = 1.0
        self.emergency_mode = False

        self.total_bioink_produced = 0.0

    def _blend_earth(self, insitu_available, earth_available, power_available, insitu_ratio_target):
        """Combina Insitu_Bioink_Store con Earth_Bioink_Store (incluye
        MINESA) respetando el ratio objetivo (ajustado en emergencia);
        escala por disponibilidad y potencia. Devuelve las cantidades reales
        de cada fraccion, la potencia usada y la masa mezclada resultante."""
        blend_target = MAX_BLEND_THROUGHPUT
        insitu_target = blend_target * insitu_ratio_target
        earth_target = blend_target * (1 - insitu_ratio_target)
        power_target = blend_target * POWER_PER_KG_BLEND

        scale = 1.0
        for available, target in (
            (insitu_available, insitu_target), (earth_available, earth_target),
            (power_available, power_target),
        ):
            if target > 0:
                scale = min(scale, available / target)
        scale = max(0.0, min(1.0, scale))

        insitu_actual = insitu_target * scale
        earth_actual = earth_target * scale
        power_actual = power_target * scale
        blended_mass = insitu_actual + earth_actual

        return insitu_actual, earth_actual, power_actual, blended_mass

    def _homogenize(self, blended_mass):
        """Desgasifica la blend final (perdida de volatiles); devuelve la
        masa lista para Final_Bioink_Store."""
        return blended_mass * (1 - DEGAS_LOSS_FRACTION)

    def apply(self, sim_id, state):
        """Decide el flujo de esta etapa a partir del estado actual, lo
        envia a BioSim (a los dos Injectors reales en paralelo, ver
        MODULE_INSITU/MODULE_EARTH arriba) y actualiza ratios/calidad. Call
        BEFORE advance_tick (y despues de BioinkProcessing.apply() en el
        mismo tick, para que .viscosity ya este actualizada)."""
        insitu_available = state["modules"]["Insitu_Bioink_Store"]["properties"]["currentLevel"]
        earth_available = state["modules"]["Earth_Bioink_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]

        self.emergency_mode = earth_available < EARTH_CRITICAL_THRESHOLD
        insitu_ratio_target = EMERGENCY_RATIO_INSITU if self.emergency_mode else RATIO_INSITU_TARGET

        insitu_actual, earth_actual, power_actual, blended_mass = self._blend_earth(
            insitu_available, earth_available, power_available, insitu_ratio_target)
        # Cada Injector aplica su propia parte de la perdida por
        # desgasificado, sobre su propia fraccion de masa - equivalente a
        # desgasificar la blend ya combinada, pero sin tener que combinarla
        # dentro de BioSim (que es justo lo que ResourceMover no puede
        # hacer).
        insitu_output = self._homogenize(insitu_actual)
        earth_output = self._homogenize(earth_actual)
        final_output = insitu_output + earth_output

        if blended_mass > 0:
            self.insitu_ratio = insitu_actual / blended_mass
            self.earth_ratio = earth_actual / blended_mass
        nutritional_score = 1 - abs(self.insitu_ratio - RATIO_INSITU_TARGET)
        self.bioink_quality = 0.5 * self.bioink_processing.viscosity + 0.5 * nutritional_score

        power_each = power_actual / 2.0
        set_flow(sim_id, MODULE_INSITU, "consumers/Power", power_each)
        set_flow(sim_id, MODULE_INSITU, "consumers/Biomass", insitu_actual)
        set_flow(sim_id, MODULE_INSITU, "producers/Biomass", insitu_output)

        set_flow(sim_id, MODULE_EARTH, "consumers/Power", power_each)
        set_flow(sim_id, MODULE_EARTH, "consumers/Biomass", earth_actual)
        set_flow(sim_id, MODULE_EARTH, "producers/Biomass", earth_output)

        return power_actual

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve la bioink final producida (suma
        de los dos Injectors en paralelo, ambos escriben en
        Final_Bioink_Store)."""
        insitu_out = read_actual_flow(state, MODULE_INSITU, "producers", "Biomass")
        earth_out = read_actual_flow(state, MODULE_EARTH, "producers", "Biomass")
        bioink_out = insitu_out + earth_out
        self.total_bioink_produced += bioink_out
        return bioink_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "insitu": self.insitu_ratio,
            "earth": self.earth_ratio,
            "quality": self.bioink_quality,
            "bioink": self.total_bioink_produced,
            "emerg": self.emergency_mode,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
