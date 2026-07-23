# src/modulos/fusarium_fermenter.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer, trigger_fusarium_shutdown, end_fusarium_shutdown

MODULE = "Fermentador_Fusarium"
CLIMATE_MODULE = "Fermentador_Fusarium_Climate"

# Fusarium venenatum is the filamentous fungus behind Quorn-style mycoprotein:
# it respires an organic substrate aerobically (no CO2 fixation, unlike
# Cupriavidus) and grows as fibrous hyphae whose texture mimics meat. This is
# the SECOND fermenter (F2) in the chain: its main substrate is the Biomass
# harvested by CupriavidusFermenter (F1, see Biomasa_Cupriavidus_Store in the
# XML), and its own respiration CO2 is returned to CO2_Store, closing the
# loop back into F1's own CO2Consumer. Follows the same viability/backup
# pattern as cupriavidus_fermenter.py, but unlike it there is no batch
# harvest here: real mycoprotein fermentation runs as a continuous culture
# (closer to a chemostat than a fed-batch reactor), so product is exported
# every tick instead of accumulated and harvested periodically.
#
# CO2Consumer here is a pure pairing dummy (see CO2_Fusarium_Input_Store in
# the XML): this fermenter only PRODUCES CO2 (respiration byproduct), it
# never consumes it as a carbon source - but BioSim's ResourceMover requires
# a same-type consumer present on the module for its producer to push
# anything (verified with Fermentador_Cupriavidus's Biomass/Food/DryWaste
# producers, see the XML comment there). The biomassConsumer/biomassProducer
# pair, by contrast, is real on both sides (Biomasa_Cupriavidus_Store in,
# Biomasa_Fusarium_Store out) - no dummy needed there, the pairing
# requirement is already satisfied by the genuine cross-fermenter link.
#
# SECONDARY carbon source: F2 also consumes the acetate F1 excretes as an
# overflow byproduct (Acetato_Store, see the XML) - real biology, filamentous
# fungi like Fusarium can assimilate acetate via the glyoxylate cycle, just
# less efficiently than a richer organic substrate. Before this, F1 harvested
# acetate but nothing ever consumed it - it just piled up unused in
# Acetato_Store forever. dryWasteConsumer needs no matching dryWasteProducer
# on this module to draw (that pairing requirement only applies to the
# PRODUCER side of ResourceMover, verified earlier this session) - F2 only
# consumes acetate, it doesn't produce any solid waste of its own.
#
# TERTIARY carbon source: F2 also consumes a small amount of PHB_Store (the
# same polyhydroxybutyrate F1 produces, normally reserved for
# ProcesadoBiotinta_Centrifugado as the biotinta binder - see that module).
# Deliberately the smallest and least efficient of the three sources (see
# PHB_PER_KG/YIELD_BIOMASS_PHB below) - scaled independently, same pattern
# as acetate, so it never throttles the primary Biomasa_F1 substrate, and
# tuned small enough that it doesn't meaningfully compete with what
# ProcesadoBiotinta_Centrifugado needs from the same PHB_Store.

TEMP_MIN, TEMP_OPT_MIN, TEMP_OPT_MAX, TEMP_MAX = 15.0, 25.0, 30.0, 37.0
TEMP_SETPOINT = 27.5
CLIMATE_POWER = 400.0
CLIMATE_GREY_WATER = 0.3

CULTURE_CAPACITY = 100.0   # kg, bioreactor carrying capacity
CULTURE_INOCULUM = 5.0     # kg, standing hyphal population at startup
GROWTH_RATE = 0.05         # logistic growth rate/tick

# Per-kg-of-culture demand rates (mirrors cupriavidus_fermenter.py's r_seco/r_agua/r_energia)
SUBSTRATE_PER_KG = 0.08    # kg Biomasa_F1 consumed / kg culture / tick
O2_PER_KG_SUBSTRATE = 1.0  # mol O2 / mol substrate consumed (aerobic respiration)
WATER_PER_KG = 0.02        # L grey water (process water) / kg culture / tick
POWER_PER_KG = 2.0         # W / kg culture / tick (mixing, sensors, pumps)

# Acetato: fuente de carbono SECUNDARIA (ver modulo docstring) - deliberadamente
# mas pequena que SUBSTRATE_PER_KG, es un complemento al sustrato principal
# de F1, no un sustituto.
ACETATE_PER_KG = 0.02          # kg acetato consumido / kg cultivo / tick
O2_PER_KG_ACETATE = 1.0        # mol O2 / kg acetato consumido (respiracion aerobica)

# PHB: fuente de carbono TERCIARIA, aun mas pequena que el acetato - ver
# modulo docstring. El polihidroxibutirato es un polimero de reserva de
# carbono (el mismo material que F1 acumula como PHB_Store); algunos hongos
# filamentosos pueden depolimerizarlo y asimilarlo, aunque de forma marginal
# frente a un sustrato organico rico. Deliberadamente pequena para no competir
# con lo que ProcesadoBiotinta_Centrifugado necesita del mismo PHB_Store como
# aglutinante (ver procesado_biotinta.py) - ver PHB_PER_KG.
PHB_PER_KG = 0.01               # kg PHB consumido / kg cultivo / tick
O2_PER_KG_PHB = 1.0             # mol O2 / kg PHB consumido (respiracion aerobica)

# Mass balance of substrate consumed: partly retained as new fungal biomass
# (the mycoprotein product), the rest respired away as CO2.
YIELD_BIOMASS = 0.5             # kg fungal biomass produced / kg substrate consumed
CO2_PER_KG_SUBSTRATE = 15.0     # mol CO2 respired / kg substrate consumed
PROTEIN_CONTENT = 0.45          # fraction of dry-weight product that is protein (reporting only)

# El ciclo del glioxilato que permite asimilar acetato es menos eficiente que
# la ruta principal desde Biomasa_F1 (biomasa organica ya "rica") - menor
# rendimiento de biomasa, mas CO2 respirado por kg de carbono procesado.
YIELD_BIOMASS_ACETATE = 0.3     # kg biomasa fungica producida / kg acetato consumido
CO2_PER_KG_ACETATE = 8.0        # mol CO2 respirado / kg acetato consumido

# Depolimerizar PHB (un polimero de reserva, no un azucar/organico simple) es
# menos eficiente todavia que el ciclo del glioxilato del acetato - menor
# rendimiento de biomasa, mas CO2 respirado por kg de carbono procesado que
# CUALQUIERA de las otras dos vias.
YIELD_BIOMASS_PHB = 0.2         # kg biomasa fungica producida / kg PHB consumido
CO2_PER_KG_PHB = 10.0           # mol CO2 respirado / kg PHB consumido

STARVATION_THRESHOLD = 0.3
STARVATION_MORTALITY = 0.01

# F1 (Cupriavidus) entrega Biomasa_F1 en lotes de golpe cada 72 ticks, no de
# forma continua - un SUBSTRATE_PER_KG alto (necesario para que F2 pueda
# atacar esos picos de golpe y aprovecharlos, en vez de dejarlos sin usar en
# el buffer) implica que F2 pasa tramos hambriento entre lotes. Se probo
# bajar SUBSTRATE_PER_KG para evitar la hambruna (ver git log), pero eso solo
# cambiaba el cuello de botella: F2 dejaba de aprovechar los picos y
# Biomasa_Cupriavidus_Store se acumulaba sin usar - menos produccion total,
# no mas. La hambruna periodica en si no es el problema; el problema real era
# que VIABILITY_DECAY_PER_TICK (antes 0.01) era 10x VIABILITY_GROWTH_PER_TICK
# (antes 0.001) y viability_backup nunca se regeneraba - unas pocas hambrunas
# agotaban el respaldo y dejaban la recuperacion a +0.001/tick durante
# cientos de ticks (verificado en vivo: viab cayo a 0.0 hacia el tick 864 y
# tardo mas de 600 ticks en volver a 0.4). Arreglado ahi en vez de limitar el
# ritmo: decay/growth mucho menos asimetricos y el respaldo se regenera solo
# con el tiempo (BACKUP_REGEN_PER_TICK) en vez de ser un recurso de un solo
# uso - F2 puede seguir atacando los picos de F1 a fondo sin quedar expuesto
# a un colapso prolongado si alguno le pilla mal.
#
# Medido en vivo (3000 ticks, F1+F2 acoplados reales): F2 pasa el 71% de los
# ticks totalmente sin sustrato (scale=0) y solo el 29% alimentado (con
# scale~0.98 cuando lo esta) - con la relacion 4:3 anterior (0.003/0.004),
# eso dejaba viab estabilizado en ~0.45, muy por debajo del ~1.0 de F1 (que
# no depende de las entregas por lotes de otro modulo, nunca pasa hambre).
# Recalibrado en dos pasadas: una simulacion offline de solo la formula de
# viability (sin el resto del acoplamiento real) contra esa misma secuencia
# de scale sugirio 0.010/0.0025 (4:1) para un equilibrio ~0.83 - probado en
# vivo, se paso de largo a ~0.96-0.99 (un cultivo mas sano crece mas rapido,
# lo que cambia su propia demanda de sustrato y por tanto el propio scale -
# feedback que la simulacion offline no capturaba). Bajado a 0.006/0.003
# (2:1) y reconfirmado en vivo: equilibrio real ~0.83-0.90. La asimetria
# sigue favoreciendo el crecimiento, no el declive como en el bug original
# de mas arriba, asi que no hay riesgo de repetir aquel colapso.
VIABILITY_GROWTH_PER_TICK = 0.006
VIABILITY_DECAY_PER_TICK = 0.003
REINOCULATION_THRESHOLD = 0.30
REINOCULATION_COST = 0.10
BACKUP_INITIAL_VIABILITY = 0.85
BACKUP_REGEN_PER_TICK = 0.0005  # el respaldo se regenera solo cuando no se usa para rescatar


class FusariumFermenter:
    """Stateful controller for the Fermentador_Fusarium bioreactor (F2):
    logistic culture growth gated by temperature efficiency and viability,
    demand for Biomasa_F1/Acetato/O2/water/power scaled to the current
    culture size AND to how much substrate Biomasa_Cupriavidus_Store and
    Acetato_Store (F1's two outputs) can actually supply, a backup culture
    used to reinoculate when viability drops critically low, and continuous
    (non-batched) export of fibrous mycoprotein plus respiration CO2 fed
    back into CO2_Store."""

    NAME = "fusarium_fermenter"

    def __init__(self, culture_capacity=CULTURE_CAPACITY):
        self.culture_capacity = culture_capacity

        self.culture_biomass = CULTURE_INOCULUM

        self.viability = 1.0
        self.viability_backup = BACKUP_INITIAL_VIABILITY

        self.temperature = TEMP_SETPOINT

        self.total_substrate_consumed = 0.0
        self.total_acetate_consumed = 0.0
        self.total_phb_consumed = 0.0
        self.total_o2_consumed = 0.0
        self.total_water_consumed = 0.0
        self.total_biomass_produced = 0.0
        self.total_co2_produced = 0.0
        # Suma toda la potencia real de la etapa F2: el Injector principal +
        # su climatizacion (incluida mientras _shutdown_fault esta activo,
        # ver apply() - la climatizacion sigue funcionando aunque F2 este
        # parado) - usado por reporting.success_metrics() junto con el de F1.
        self.total_power_consumed = 0.0

        # Fermentador_Fusarium es un Injector generico (mismo tipo que
        # CompresorFiltro_Injector) - cualquier averia le pone TODOS sus
        # flujos a 0 de golpe, y llamar a set_flow mientras esta activa
        # corrompe su "initialFlowRates" (verificado en vivo esta sesion,
        # mismo mecanismo que documenta filter_compressor.py) dejando el
        # modulo roto incluso despues de reparar. apply() debe evitar
        # set_flow por completo mientras _shutdown_fault este activo.
        self._shutdown_fault = FaultTimer()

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

        # Reinoculation from the preserved backup culture (same pattern as
        # cupriavidus_fermenter.py): the backup loses viability when used to
        # rescue the main culture, but - a diferencia de cupriavidus_fermenter
        # y de la primera version de este modulo - se regenera solo (lento)
        # cuando no esta rescatando, para que no sea un recurso de un solo
        # uso que deje al fermentador expuesto tras una mala racha.
        if self.viability < REINOCULATION_THRESHOLD and self.viability_backup > 0:
            recovered = self.viability_backup * 0.5
            self.viability = min(1.0, self.viability + recovered)
            self.viability_backup = max(0.0, self.viability_backup - REINOCULATION_COST)
            # Tambien re-siembra biomasa minima si el cultivo principal se ha
            # extinguido (o casi) - mismo motivo que cupriavidus_fermenter.py:
            # STARVATION_MORTALITY compuesto cada tick con scale=0 puede vaciar
            # culture_biomass a 0, y el crecimiento logistico de _grow_culture()
            # es proporcional a la biomasa actual (b * (1 - b/k)) - con b=0 no
            # puede volver a crecer NUNCA, por muy sana que quede la viabilidad
            # (extincion permanente irreversible, verificado en vivo esta
            # sesion tras un fusarium-shutdown de 1500 ticks). Un cultivo de
            # respaldo real deberia poder reiniciar una poblacion extinta.
            self.culture_biomass = max(self.culture_biomass, CULTURE_INOCULUM)
        elif self.viability_backup < BACKUP_INITIAL_VIABILITY:
            self.viability_backup = min(BACKUP_INITIAL_VIABILITY,
                                         self.viability_backup + BACKUP_REGEN_PER_TICK)

    def trigger_shutdown(self, sim_id, duration, intensity="SEVERE_MALF"):
        """Forces a total shutdown of Fermentador_Fusarium (F2) to start
        NOW, for `duration` ticks - all-or-nothing, same as
        FilterCompressor.trigger_storm (Fermentador_Fusarium is a plain
        Injector too). apply() skips every set_flow call while this is
        active - see _shutdown_fault in __init__. Auto-clears when the
        window closes."""
        trigger_fusarium_shutdown(sim_id, intensity)
        self._shutdown_fault.start(duration)

    def apply(self, sim_id, state):
        """Decides this tick's substrate/gas/water/power draw from the
        current culture size and state (including how much Biomasa_F1 and
        Acetato are actually available), sends everything to BioSim, grows
        the culture, and exports this tick's mycoprotein/CO2 continuously.
        Call BEFORE advance_tick. Returns the main injector's actual power
        request."""
        if self._shutdown_fault.tick():
            end_fusarium_shutdown(sim_id)

        if self._shutdown_fault.active:
            # Ver el comentario en __init__ - ni un set_flow mientras dura,
            # ni siquiera en producers/Biomass o producers/CO2 (BioSim ya
            # los pone a 0 el solo; tocarlos aqui es lo que corrompe
            # initialFlowRates). Climate SI sigue funcionando (es un modulo
            # XML distinto, Fermentador_Fusarium_Climate, no afectado por
            # esta averia).
            climate_power = self._update_climate(sim_id, state)
            self.total_power_consumed += climate_power
            self._grow_culture(0.0)
            self._update_viability(0.0)
            return 0.0

        climate_power = self._update_climate(sim_id, state)
        efficiency = self._temperature_efficiency()

        substrate_available = state["modules"]["Biomasa_Cupriavidus_Store"]["properties"]["currentLevel"]
        acetate_available = state["modules"]["Acetato_Store"]["properties"]["currentLevel"]
        phb_available = state["modules"]["PHB_Store"]["properties"]["currentLevel"]
        o2_available = state["modules"]["O2_Store"]["properties"]["currentLevel"]
        water_available = state["modules"]["Grey_Water_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]

        substrate_target = self.culture_biomass * SUBSTRATE_PER_KG * efficiency * self.viability
        o2_target = substrate_target * O2_PER_KG_SUBSTRATE
        water_target = self.culture_biomass * WATER_PER_KG
        power_target = self.culture_biomass * POWER_PER_KG

        # Scaling down proportionally when Biomasa_F1 (or any other input)
        # falls short of what's needed - same demand/available ratio pattern
        # used by every other module in this project. Acetato NO entra aqui
        # a proposito (ver bloque de abajo): Acetato_Store empieza vacio y
        # tarda en llenarse (solo lo alimentan las cosechas de F1), asi que
        # meterlo en este mismo scale estrangularia TODA la produccion de F2
        # por falta de un recurso que es solo secundario - justo el bug que
        # se detecto al escribir el test de integracion de este cambio.
        scale = 1.0
        for available, target in (
            (substrate_available, substrate_target), (o2_available, o2_target),
            (water_available, water_target), (power_available, power_target),
        ):
            if target > 0:
                scale = min(scale, available / target)
        scale = max(0.0, min(1.0, scale))

        substrate_actual = substrate_target * scale
        o2_actual_substrate = o2_target * scale
        water_actual = water_target * scale
        power_actual = power_target * scale

        # Acetato: fuente de carbono SECUNDARIA y NO bloqueante - su propio
        # scale independiente del camino principal, limitado por su propia
        # disponibilidad y por el O2 que quede libre despues de servir al
        # sustrato principal (nunca pide mas O2 del que sobra, para no
        # exceder o2_available en conjunto).
        acetate_target = self.culture_biomass * ACETATE_PER_KG * efficiency * self.viability
        o2_target_acetate = acetate_target * O2_PER_KG_ACETATE
        o2_remaining = max(0.0, o2_available - o2_actual_substrate)

        acetate_scale = 1.0
        for available, target in ((acetate_available, acetate_target), (o2_remaining, o2_target_acetate)):
            if target > 0:
                acetate_scale = min(acetate_scale, available / target)
        acetate_scale = max(0.0, min(1.0, acetate_scale))

        acetate_actual = acetate_target * acetate_scale
        o2_actual_acetate = o2_target_acetate * acetate_scale

        # PHB: fuente de carbono TERCIARIA, mismo patron independiente que el
        # acetato - su propio scale, limitado por su propia disponibilidad y
        # por el O2 que quede libre despues de sustrato principal + acetato
        # (nunca pide mas O2 del que sobra, para no exceder o2_available en
        # conjunto). Deliberadamente pequena (ver PHB_PER_KG) para no competir
        # con lo que ProcesadoBiotinta_Centrifugado necesita del mismo
        # PHB_Store.
        phb_target = self.culture_biomass * PHB_PER_KG * efficiency * self.viability
        o2_target_phb = phb_target * O2_PER_KG_PHB
        o2_remaining_for_phb = max(0.0, o2_available - o2_actual_substrate - o2_actual_acetate)

        phb_scale = 1.0
        for available, target in ((phb_available, phb_target), (o2_remaining_for_phb, o2_target_phb)):
            if target > 0:
                phb_scale = min(phb_scale, available / target)
        phb_scale = max(0.0, min(1.0, phb_scale))

        phb_actual = phb_target * phb_scale
        o2_actual_phb = o2_target_phb * phb_scale
        o2_actual = o2_actual_substrate + o2_actual_acetate + o2_actual_phb

        # El ciclo del glioxilato (via acetato) es menos eficiente que la
        # ruta principal desde Biomasa_F1, y depolimerizar PHB todavia menos
        # - ver YIELD_BIOMASS_ACETATE/CO2_PER_KG_ACETATE y
        # YIELD_BIOMASS_PHB/CO2_PER_KG_PHB mas arriba.
        biomass_produced = (substrate_actual * YIELD_BIOMASS + acetate_actual * YIELD_BIOMASS_ACETATE
                             + phb_actual * YIELD_BIOMASS_PHB)
        co2_produced = (substrate_actual * CO2_PER_KG_SUBSTRATE + acetate_actual * CO2_PER_KG_ACETATE
                         + phb_actual * CO2_PER_KG_PHB)

        # El crecimiento/viabilidad del cultivo siguen ligados solo al scale
        # del sustrato PRINCIPAL - el acetato aporta produccion extra sin
        # ser necesario para la supervivencia/crecimiento del cultivo,
        # coherente con ser una fuente secundaria/complementaria.
        self._grow_culture(scale)
        self._update_viability(scale)

        self.total_substrate_consumed += substrate_actual
        self.total_acetate_consumed += acetate_actual
        self.total_phb_consumed += phb_actual
        self.total_o2_consumed += o2_actual
        self.total_water_consumed += water_actual
        self.total_power_consumed += power_actual + climate_power

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/GreyWater", water_actual)
        set_flow(sim_id, MODULE, "consumers/O2", o2_actual)

        # Real cross-fermenter link: draws Biomasa_F1 as substrate, exports
        # fibrous mycoprotein - continuous, no batch accumulator.
        set_flow(sim_id, MODULE, "consumers/Biomass", substrate_actual)
        set_flow(sim_id, MODULE, "producers/Biomass", biomass_produced)

        # Acetato: fuente de carbono secundaria (ver modulo docstring) - solo
        # consumers/DryWaste, no hay producers/DryWaste (F2 no genera
        # residuo solido propio, solo metaboliza el acetato de F1).
        set_flow(sim_id, MODULE, "consumers/DryWaste", acetate_actual)

        # PHB: fuente de carbono terciaria (ver modulo docstring) - solo
        # consumers/Food (PHB_Store es tipo Food), sin producers/Food: F2 no
        # genera nada de tipo Food, solo consume PHB como fuente de carbono
        # marginal.
        set_flow(sim_id, MODULE, "consumers/Food", phb_actual)

        # CO2Consumer is a pure pairing dummy (see module docstring); CO2Producer
        # is the real link that feeds respiration CO2 back into CO2_Store.
        set_flow(sim_id, MODULE, "consumers/CO2", co2_produced)
        set_flow(sim_id, MODULE, "producers/CO2", co2_produced)

        return power_actual

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns (biomass_produced, co2_produced)."""
        biomass_out = read_actual_flow(state, MODULE, "producers", "Biomass")
        co2_out = read_actual_flow(state, MODULE, "producers", "CO2")

        self.total_biomass_produced += biomass_out
        self.total_co2_produced += co2_out

        return biomass_out, co2_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "culture": self.culture_biomass,
            "viab": self.viability,
            "viab_bk": self.viability_backup,
            "temp": self.temperature,
            "biomass": self.total_biomass_produced,
            "protein": self.total_biomass_produced * PROTEIN_CONTENT,
            "co2_ret": self.total_co2_produced,
            "acetate_in": self.total_acetate_consumed,
            "phb_in": self.total_phb_consumed,
            "power_tot": self.total_power_consumed,
            "shutdown": self._shutdown_fault.active,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
