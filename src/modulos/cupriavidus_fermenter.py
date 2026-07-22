# src/modulos/cupriavidus_fermenter.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Fermentador_Cupriavidus"
CLIMATE_MODULE = "Fermentador_Cupriavidus_Climate"
H2_TAP_MODULE = "Fermentador_Cupriavidus_H2"

# Cupriavidus necator (formerly Ralstonia eutropha / Alcaligenes eutrophus) is
# a chemolithoautotrophic "Knallgas" bacterium: it fixes CO2 via the Calvin-
# Benson-Bassham cycle using H2 as electron donor and O2 as terminal electron
# acceptor (aerobic hydrogenase). Under nutrient limitation it diverts carbon
# flux from growth into polyhydroxybutyrate (PHB), a storage bioplastic, and
# excretes some acetate as an overflow byproduct. Follows the viability/
# backup pattern from mars-to-table's fermentation.py, the logistic-growth
# pattern from trichoderma.py, and the periodic-harvest pattern from
# entomoculture.py.
#
# H2 IS NOT a connector Injector/ResourceMover can have (verified against the
# real server: ClassCastException, Injector does not implement Java's
# H2Consumer interface - only OGS and CRS do). H2 is drawn instead via a
# dedicated CRS module (Fermentador_Cupriavidus_H2, see the XML), controlled
# only by consumers/Power exactly like the VCCR-based CO2Capturer: CRS derives
# CO2Needed=power/36 and H2Needed=CO2Needed*4 internally (fixed Sabatier
# reaction, CO2 + 4H2 -> CH4 + 2H2O) and self-balances by refunding whichever
# reagent isn't limiting - which also means its CO2Consumer/H2Consumer
# actualFlowRates get overwritten by that refund and can't be trusted for
# metrics. The reliable ground truth is its Methane output (1 mol CH4 per mol
# of CO2 that actually reacted), used below to derive true H2/CO2 consumption.
# This ties our H2 draw to CRS's fixed 1:4 CO2:H2 ratio, NOT the 6:1 Knallgas
# ratio (H2_PER_CO2) this class models biologically for the fermenter's own
# CO2Consumer - the two are tracked as separate CO2 sinks (see
# total_co2_consumed vs total_co2_consumed_by_h2_tap), not force-reconciled.

TEMP_MIN, TEMP_OPT_MIN, TEMP_OPT_MAX, TEMP_MAX = 16.0, 28.0, 33.0, 38.0
TEMP_SETPOINT = 30.0
CLIMATE_POWER = 400.0
CLIMATE_GREY_WATER = 0.3

CULTURE_CAPACITY = 100.0   # kg, bioreactor carrying capacity
CULTURE_INOCULUM = 5.0     # kg, left in the reactor after each harvest
GROWTH_RATE = 0.05         # logistic growth rate/tick

# Per-kg-of-culture demand rates (mirrors trichoderma.py's r_seco/r_agua/r_energia)
CO2_PER_KG = 0.05      # mol CO2 fixed / kg culture / tick
H2_PER_CO2 = 6.0       # biological Knallgas ratio: ~6 mol H2 per mol CO2 fixed
O2_PER_CO2 = 2.0       # ~2 mol O2 per mol CO2 fixed
WATER_PER_KG = 0.02    # L grey water (process water) / kg culture / tick
POWER_PER_KG = 2.0     # W / kg culture / tick (mixing, sensors, pumps)

CRS_CO2_PER_WATT = 1.0 / 36.0  # matches VCCRLinear-style LINEAR_MULTIPLICATIVE_FACTOR in CRS.java
CRS_H2_PER_CO2 = 4.0           # CRS's own fixed Sabatier ratio
CRS_POWER_PER_H2 = 1.0 / (CRS_CO2_PER_WATT * CRS_H2_PER_CO2)  # power needed per mol H2 requested

CONVERSION_EFFICIENCY = 0.4  # fraction of fixed CO2-carbon actually retained as product (rest respired)
RATIO_BIOMASS = 0.25
RATIO_PHB = 0.65
RATIO_ACETATE = 0.10

STARVATION_THRESHOLD = 0.3
STARVATION_MORTALITY = 0.01

VIABILITY_GROWTH_PER_TICK = 0.001
VIABILITY_DECAY_PER_TICK = 0.01
REINOCULATION_THRESHOLD = 0.30
REINOCULATION_COST = 0.10
BACKUP_INITIAL_VIABILITY = 0.85
# El respaldo se regenera solo (despacio) cuando no hace falta para
# rescatar - alineado con fusarium_fermenter.py (F2) esta misma sesion: un
# respaldo de un solo uso (el comportamiento original de F1) lo dejaba sin
# ninguna red de seguridad el resto de la mision en cuanto se agotaba una
# vez (verificado en vivo: tras un fallo de CO2 lo bastante largo,
# viability_backup se quedaba clavado en 0 el resto de la mision entera).
BACKUP_REGEN_PER_TICK = 0.0005

TICKS_PER_BATCH = 72     # ~3 days: typical batch duration for high-PHB-content C. necator fermentation
HARVEST_FRACTION = 0.5   # fraction of culture biomass harvested as product; rest stays as inoculum


class CupriavidusFermenter:
    """Stateful controller for the Fermentador_Cupriavidus bioreactor:
    logistic culture growth gated by temperature efficiency and viability,
    demand for CO2/O2/water/power scaled to the current culture size, H2 drawn
    via a separate CRS "tap" (see module docstring), a backup culture used to
    reinoculate when viability drops critically low, and batch production of
    Biomass/PHB/Acetate harvested periodically instead of dribbled out
    continuously."""

    NAME = "cupriavidus_fermenter"

    def __init__(self, culture_capacity=CULTURE_CAPACITY, ticks_per_batch=TICKS_PER_BATCH,
                 h2_per_co2=H2_PER_CO2, o2_per_co2=O2_PER_CO2):
        self.culture_capacity = culture_capacity
        self.ticks_per_batch = ticks_per_batch
        self.h2_per_co2 = h2_per_co2
        self.o2_per_co2 = o2_per_co2

        self.culture_biomass = CULTURE_INOCULUM

        self.viability = 1.0
        self.viability_backup = BACKUP_INITIAL_VIABILITY

        self.temperature = TEMP_SETPOINT

        self.ticks_in_batch = 0
        self.batch_phb = 0.0
        self.batch_acetate = 0.0
        self.batches_harvested = 0

        self.total_co2_consumed = 0.0
        self.total_o2_consumed = 0.0
        self.total_water_consumed = 0.0
        self.total_co2_consumed_by_h2_tap = 0.0
        self.total_h2_consumed_by_h2_tap = 0.0
        self.total_biomass_produced = 0.0
        # Nivel ACTUAL (no acumulado) de H2_Store - mismo motivo que
        # grey_lvl/potable_lvl en higiene_grey_water.py: da visibilidad
        # directa a un store que, si no, no aparece en ningun sitio del
        # reporte (H2 solo se leia para calcular scale, nunca se guardaba).
        self.h2_level = 0.0
        self.total_phb_produced = 0.0
        self.total_acetate_produced = 0.0
        # Suma TODA la potencia real de la etapa F1: el Injector principal +
        # su climatizacion + el grifo de H2 (CRS) - usado por
        # reporting.success_metrics() para "autonomia energetica" (cuanto
        # CO2 marciano se procesa por unidad de energia gastada en
        # fermentar). Nada mas de este modulo necesitaba el total hasta
        # ahora (apply() ya calculaba cada termino, solo faltaba acumularlo).
        self.total_power_consumed = 0.0

    def _temperature_efficiency(self):
        t = self.temperature
        if t < TEMP_MIN:
            return 0.0
        elif t <= TEMP_OPT_MIN:
            return (t - TEMP_MIN) / (TEMP_OPT_MIN - TEMP_MIN)
        elif t <= TEMP_OPT_MAX:
            return 1.0
        elif t < TEMP_MAX:
            return 1.0 - (t - TEMP_OPT_MAX) / (TEMP_MAX - TEMP_OPT_MAX)
        else:
            return 0.0

    def _update_climate(self, sim_id, state):
        """Devuelve la potencia real pedida por la climatizacion este tick
        (CLIMATE_POWER o 0.0) - apply() la suma a total_power_consumed."""
        cabin_temp = state["modules"]["Crew_Quarters_Environment"]["properties"]["temperature"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        grey_water_available = state["modules"]["Grey_Water_Store"]["properties"]["currentLevel"]

        if power_available >= CLIMATE_POWER:
            self.temperature += (TEMP_SETPOINT - self.temperature) * 0.05
            set_flow(sim_id, CLIMATE_MODULE, "consumers/Power", CLIMATE_POWER)
            climate_power = CLIMATE_POWER
        else:
            self.temperature += (cabin_temp - self.temperature) * 0.1
            set_flow(sim_id, CLIMATE_MODULE, "consumers/Power", 0.0)
            climate_power = 0.0

        if grey_water_available >= CLIMATE_GREY_WATER:
            set_flow(sim_id, CLIMATE_MODULE, "consumers/GreyWater", CLIMATE_GREY_WATER)
        else:
            set_flow(sim_id, CLIMATE_MODULE, "consumers/GreyWater", 0.0)

        return climate_power

    def _grow_culture(self, scale):
        growth_factor = self._temperature_efficiency() * self.viability * scale
        b, k = self.culture_biomass, self.culture_capacity
        self.culture_biomass += GROWTH_RATE * growth_factor * b * (1 - b / k)

    def _update_viability(self, scale):
        if scale > 0:
            self.viability = min(1.0, self.viability + VIABILITY_GROWTH_PER_TICK * scale)
        else:
            self.viability = max(0.0, self.viability - VIABILITY_DECAY_PER_TICK)

        if scale < STARVATION_THRESHOLD:
            self.culture_biomass *= (1 - STARVATION_MORTALITY)

        # Reinoculation from the preserved backup culture (mars-to-table's
        # fermentation.py pattern): the backup only loses viability when used
        # to rescue the main culture, it doesn't decay on its own in storage -
        # and (aligned with fusarium_fermenter.py/F2 this session) it
        # regenerates slowly on its own whenever it isn't actively rescuing,
        # instead of being a single-use resource that leaves F1 with no
        # safety net for the rest of the mission after one bad stretch.
        if self.viability < REINOCULATION_THRESHOLD and self.viability_backup > 0:
            recovered = self.viability_backup * 0.5
            self.viability = min(1.0, self.viability + recovered)
            self.viability_backup = max(0.0, self.viability_backup - REINOCULATION_COST)
            # Tambien re-siembra biomasa minima si el cultivo principal se ha
            # extinguido (o casi) - sin esto, un fallo lo bastante largo/
            # severo hace que STARVATION_MORTALITY (compuesto cada tick con
            # scale=0) vacie culture_biomass a 0, y el crecimiento logistico
            # de _grow_culture() es proporcional a la biomasa actual (b * (1
            # - b/k)) - con b=0 no puede volver a crecer NUNCA, por muy sana
            # que quede la viabilidad (extincion permanente irreversible,
            # verificado en vivo esta sesion: culture_biomass se quedaba en
            # 0.0 mas de 1000 ticks despues de reparar un fallo de 1500
            # ticks). Un cultivo de respaldo real deberia poder reiniciar una
            # poblacion extinta, no solo curar la salud de una que ya existe.
            self.culture_biomass = max(self.culture_biomass, CULTURE_INOCULUM)
        elif self.viability_backup < BACKUP_INITIAL_VIABILITY:
            self.viability_backup = min(BACKUP_INITIAL_VIABILITY,
                                         self.viability_backup + BACKUP_REGEN_PER_TICK)

    def apply(self, sim_id, state):
        """Decides this tick's gas/water/power draw and H2-tap power from the
        current culture size and state, sends everything to BioSim, grows the
        culture, and harvests a batch if it's time. Call BEFORE advance_tick.
        Returns the main injector's actual power request."""
        climate_power = self._update_climate(sim_id, state)
        efficiency = self._temperature_efficiency()

        co2_available = state["modules"]["CO2_Store"]["properties"]["currentLevel"]
        o2_available = state["modules"]["O2_Store"]["properties"]["currentLevel"]
        water_available = state["modules"]["Grey_Water_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        h2_available = state["modules"]["H2_Store"]["properties"]["currentLevel"]
        self.h2_level = h2_available

        co2_target = self.culture_biomass * CO2_PER_KG * efficiency * self.viability
        o2_target = co2_target * self.o2_per_co2
        water_target = self.culture_biomass * WATER_PER_KG
        power_target = self.culture_biomass * POWER_PER_KG
        # h2_target usa la proporcion biologica real (Knallgas, ver
        # H2_PER_CO2) - F1 no puede consumir H2 por si mismo (ningun
        # Injector implementa H2Consumer, ver el docstring del modulo), pero
        # SI puede leer el nivel de H2_Store y usarlo como restriccion dura
        # mas en scale, igual que CO2/O2/agua/potencia. La extraccion fisica
        # real sigue pasando por el grifo del CRS mas abajo (h2_tap_power),
        # ahora dimensionado con h2_actual (post-scale) en vez del target sin
        # restringir, para que ambos efectos de una escasez de H2 -frenar el
        # crecimiento real Y pedir menos al CRS- esten alineados.
        h2_target = co2_target * self.h2_per_co2

        scale = 1.0
        for available, target in (
            (co2_available, co2_target), (o2_available, o2_target),
            (water_available, water_target), (power_available, power_target),
            (h2_available, h2_target),
        ):
            if target > 0:
                scale = min(scale, available / target)
        scale = max(0.0, min(1.0, scale))

        co2_actual = co2_target * scale
        o2_actual = o2_target * scale
        water_actual = water_target * scale
        power_actual = power_target * scale

        product_total = co2_actual * CONVERSION_EFFICIENCY
        self.batch_phb += product_total * RATIO_PHB
        self.batch_acetate += product_total * RATIO_ACETATE
        # RATIO_BIOMASS worth of fixed carbon feeds the culture's own growth,
        # already captured by _grow_culture()'s logistic term below

        self._grow_culture(scale)
        self._update_viability(scale)

        self.total_co2_consumed += co2_actual
        self.total_o2_consumed += o2_actual
        self.total_water_consumed += water_actual

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/GreyWater", water_actual)
        set_flow(sim_id, MODULE, "consumers/O2", o2_actual)
        set_flow(sim_id, MODULE, "consumers/CO2", co2_actual)

        # H2 tap: request enough CRS power to draw h2_actual (post-scale, lo
        # que F1 realmente necesito este tick, no el deseo sin restringir)
        # mol de H2 (ver module docstring - CRS's own fixed ratio means this
        # also spends CO2, tracked separately in record_result via its
        # Methane output).
        h2_actual = h2_target * scale
        h2_tap_power = h2_actual * CRS_POWER_PER_H2
        set_flow(sim_id, H2_TAP_MODULE, "consumers/Power", h2_tap_power)

        self.total_power_consumed += power_actual + climate_power + h2_tap_power

        # --- batch harvest ---
        self.ticks_in_batch += 1
        harvested_biomass = harvested_phb = harvested_acetate = 0.0
        if self.ticks_in_batch >= self.ticks_per_batch:
            harvested_biomass = self.culture_biomass * HARVEST_FRACTION
            harvested_phb = self.batch_phb
            harvested_acetate = self.batch_acetate

            self.culture_biomass -= harvested_biomass
            self.batch_phb = 0.0
            self.batch_acetate = 0.0
            self.ticks_in_batch = 0
            self.batches_harvested += 1

        set_flow(sim_id, MODULE, "consumers/Biomass", harvested_biomass)
        set_flow(sim_id, MODULE, "producers/Biomass", harvested_biomass)
        set_flow(sim_id, MODULE, "consumers/Food", harvested_phb)
        set_flow(sim_id, MODULE, "producers/Food", harvested_phb)
        set_flow(sim_id, MODULE, "consumers/DryWaste", harvested_acetate)
        set_flow(sim_id, MODULE, "producers/DryWaste", harvested_acetate)

        return power_actual

    def record_result(self, state):
        """Updates production/consumption metrics from the state read AFTER
        advance_tick. Returns (biomass_produced, phb_produced, acetate_produced)."""
        biomass_out = read_actual_flow(state, MODULE, "producers", "Biomass")
        phb_out = read_actual_flow(state, MODULE, "producers", "Food")
        acetate_out = read_actual_flow(state, MODULE, "producers", "DryWaste")

        self.total_biomass_produced += biomass_out
        self.total_phb_produced += phb_out
        self.total_acetate_produced += acetate_out

        # CRS's own CO2Consumer/H2Consumer actualFlowRates get overwritten by
        # its internal refund-the-non-limiting-reagent step (see module
        # docstring) - its Methane output is the only untouched, reliable
        # ground truth: 1 mol CH4 per mol of CO2 that actually reacted, and
        # H2 actually consumed is always 4x that.
        methane_out = read_actual_flow(state, H2_TAP_MODULE, "producers", "Methane")
        self.total_co2_consumed_by_h2_tap += methane_out
        self.total_h2_consumed_by_h2_tap += methane_out * CRS_H2_PER_CO2

        return biomass_out, phb_out, acetate_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "culture": self.culture_biomass,
            "viab": self.viability,
            "viab_bk": self.viability_backup,
            "temp": self.temperature,
            "batches": self.batches_harvested,
            "biomass": self.total_biomass_produced,
            "phb": self.total_phb_produced,
            "acetate": self.total_acetate_produced,
            "power_tot": self.total_power_consumed,
            # CO2 marciano consumido por F1, sumando las dos vias reales
            # (su propio CO2Consumer + lo que gasta indirectamente el grifo
            # de H2/CRS) - ver reporting.success_metrics().
            "co2_marc": self.total_co2_consumed + self.total_co2_consumed_by_h2_tap,
            "h2_lvl": self.h2_level,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
