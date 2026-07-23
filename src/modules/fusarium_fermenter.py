# src/modules/fusarium_fermenter.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer, trigger_fusarium_shutdown, end_fusarium_shutdown

MODULE = "Fusarium_Fermenter"
CLIMATE_MODULE = "Fusarium_Fermenter_Climate"

# Fusarium venenatum is the filamentous fungus behind Quorn-style mycoprotein:
# it respires an organic substrate aerobically (no CO2 fixation, unlike
# Cupriavidus) and grows as fibrous hyphae whose texture mimics meat. This is
# the SECOND fermenter (F2) in the chain: its main substrate is the Biomass
# harvested by CupriavidusFermenter (F1, see Cupriavidus_Biomass_Store in the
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
# anything (verified with Cupriavidus_Fermenter's Biomass/Food/DryWaste
# producers, see the XML comment there). The biomassConsumer/biomassProducer
# pair, by contrast, is real on both sides (Cupriavidus_Biomass_Store in,
# Fusarium_Biomass_Store out) - no dummy needed there, the pairing
# requirement is already satisfied by the genuine cross-fermenter link.
#
# SECONDARY carbon source: F2 also consumes the acetate F1 excretes as an
# overflow byproduct (Acetate_Store, see the XML) - real biology, filamentous
# fungi like Fusarium can assimilate acetate via the glyoxylate cycle, just
# less efficiently than a richer organic substrate. Before this, F1 harvested
# acetate but nothing ever consumed it - it just piled up unused in
# Acetate_Store forever. dryWasteConsumer needs no matching dryWasteProducer
# on this module to draw (that pairing requirement only applies to the
# PRODUCER side of ResourceMover, verified earlier this session) - F2 only
# consumes acetate, it doesn't produce any solid waste of its own.
#
# TERTIARY carbon source: F2 also consumes a small amount of PHB_Store (the
# same polyhydroxybutyrate F1 produces, normally reserved for
# BioinkProcessing_Centrifuge as the bioink binder - see that module).
# Deliberately the smallest and least efficient of the three sources (see
# PHB_PER_KG/YIELD_BIOMASS_PHB below) - scaled independently, same pattern
# as acetate, so it never throttles the primary Biomasa_F1 substrate, and
# tuned small enough that it doesn't meaningfully compete with what
# BioinkProcessing_Centrifuge needs from the same PHB_Store.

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

# Acetate: SECONDARY carbon source (see module docstring) - deliberately
# smaller than SUBSTRATE_PER_KG, a complement to F1's main substrate, not a
# substitute.
ACETATE_PER_KG = 0.02          # kg acetate consumed / kg culture / tick
O2_PER_KG_ACETATE = 1.0        # mol O2 / kg acetate consumed (aerobic respiration)

# PHB: TERTIARY carbon source, even smaller than acetate - see module
# docstring. Polyhydroxybutyrate is a carbon storage polymer (the same
# material F1 accumulates as PHB_Store); some filamentous fungi can
# depolymerize and assimilate it, though only marginally compared to a rich
# organic substrate. Deliberately small so it doesn't compete with what
# BioinkProcessing_Centrifuge needs from the same PHB_Store as a binder (see
# bioink_processing.py) - see PHB_PER_KG.
PHB_PER_KG = 0.01               # kg PHB consumed / kg culture / tick
O2_PER_KG_PHB = 1.0             # mol O2 / kg PHB consumed (aerobic respiration)

# Mass balance of substrate consumed: partly retained as new fungal biomass
# (the mycoprotein product), the rest respired away as CO2.
YIELD_BIOMASS = 0.5             # kg fungal biomass produced / kg substrate consumed
CO2_PER_KG_SUBSTRATE = 15.0     # mol CO2 respired / kg substrate consumed
PROTEIN_CONTENT = 0.45          # fraction of dry-weight product that is protein (reporting only)

# The glyoxylate cycle that allows assimilating acetate is less efficient
# than the main route from Biomasa_F1 (already "rich" organic biomass) -
# lower biomass yield, more CO2 respired per kg of carbon processed.
YIELD_BIOMASS_ACETATE = 0.3     # kg fungal biomass produced / kg acetate consumed
CO2_PER_KG_ACETATE = 8.0        # mol CO2 respired / kg acetate consumed

# Depolymerizing PHB (a storage polymer, not a simple sugar/organic) is even
# less efficient than the acetate glyoxylate cycle - lower biomass yield,
# more CO2 respired per kg of carbon processed than EITHER of the other two
# routes.
YIELD_BIOMASS_PHB = 0.2         # kg fungal biomass produced / kg PHB consumed
CO2_PER_KG_PHB = 10.0           # mol CO2 respired / kg PHB consumed

STARVATION_THRESHOLD = 0.3
STARVATION_MORTALITY = 0.01

# F1 (Cupriavidus) delivers Biomasa_F1 in batch spikes every 72 ticks, not
# continuously - a high SUBSTRATE_PER_KG (needed for F2 to actually attack
# those spikes and exploit them, rather than leaving them unused in the
# buffer) means F2 goes through hungry stretches between batches. Lowering
# SUBSTRATE_PER_KG to avoid the hunger was tried (see git log), but that just
# moved the bottleneck: F2 stopped exploiting the spikes and
# Cupriavidus_Biomass_Store piled up unused - less total production, not
# more. The periodic hunger itself wasn't the problem; the real problem was
# that VIABILITY_DECAY_PER_TICK (previously 0.01) was 10x
# VIABILITY_GROWTH_PER_TICK (previously 0.001) and viability_backup never
# regenerated - a few hunger cycles exhausted the backup and left recovery
# crawling at +0.001/tick for hundreds of ticks (verified live: viab dropped
# to 0.0 around tick 864 and took over 600 ticks to climb back to 0.4). Fixed
# there instead of throttling the rate: decay/growth much less asymmetric,
# and the backup regenerates on its own over time (BACKUP_REGEN_PER_TICK)
# instead of being a single-use resource - F2 can keep attacking F1's spikes
# at full strength without being exposed to a prolonged collapse if one
# catches it badly.
#
# Measured live (3000 ticks, real coupled F1+F2): F2 spends 71% of ticks
# with zero substrate at all (scale=0) and only 29% fed (at scale~0.98 when
# it is) - with the previous 4:3 ratio (0.003/0.004), that left viab settled
# around ~0.45, well below F1's ~1.0 (which doesn't depend on another
# module's batch deliveries and never goes hungry). Recalibrated in two
# passes: an offline simulation of just the viability formula (without the
# rest of the real coupling) against that same scale sequence suggested
# 0.010/0.0025 (4:1) for an equilibrium of ~0.83 - tested live, it overshot
# to ~0.96-0.99 (a healthier culture grows faster, which changes its own
# substrate demand and therefore scale itself - feedback the offline
# simulation didn't capture). Lowered to 0.006/0.003 (2:1) and reconfirmed
# live: real equilibrium ~0.83-0.90. The asymmetry still favors growth, not
# decline like in the original bug above, so there's no risk of repeating
# that collapse.
VIABILITY_GROWTH_PER_TICK = 0.006
VIABILITY_DECAY_PER_TICK = 0.003
REINOCULATION_THRESHOLD = 0.30
REINOCULATION_COST = 0.10
BACKUP_INITIAL_VIABILITY = 0.85
BACKUP_REGEN_PER_TICK = 0.0005  # the backup regenerates on its own whenever it isn't being used to rescue


class FusariumFermenter:
    """Stateful controller for the Fusarium_Fermenter bioreactor (F2):
    logistic culture growth gated by temperature efficiency and viability,
    demand for Biomasa_F1/Acetato/O2/water/power scaled to the current
    culture size AND to how much substrate Cupriavidus_Biomass_Store and
    Acetate_Store (F1's two outputs) can actually supply, a backup culture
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
        # Sums ALL of F2's real power draw: the main Injector + its climate
        # control (including while _shutdown_fault is active, see apply() -
        # climate control keeps running even while F2 is stopped) - used by
        # reporting.success_metrics() together with F1's own.
        self.total_power_consumed = 0.0

        # Fusarium_Fermenter is a plain Injector (same type as
        # FilterCompressor_Injector) - any malfunction zeroes ALL of its
        # flows at once, and calling set_flow while it's active corrupts its
        # "initialFlowRates" (verified live this session, same mechanism
        # documented in filter_compressor.py), leaving the module broken
        # even after repair. apply() must avoid set_flow entirely while
        # _shutdown_fault is active.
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
        """Returns the real power requested by climate control this tick
        (CLIMATE_POWER or 0.0) - apply() adds it to total_power_consumed."""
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
        # rescue the main culture, but - unlike cupriavidus_fermenter and
        # this module's own first version - it regenerates on its own
        # (slowly) whenever it isn't actively rescuing, so it isn't a
        # single-use resource that leaves the fermenter exposed after one
        # bad stretch.
        if self.viability < REINOCULATION_THRESHOLD and self.viability_backup > 0:
            recovered = self.viability_backup * 0.5
            self.viability = min(1.0, self.viability + recovered)
            self.viability_backup = max(0.0, self.viability_backup - REINOCULATION_COST)
            # Also reseeds a minimum biomass if the main culture has gone
            # (or nearly gone) extinct - same reason as
            # cupriavidus_fermenter.py: STARVATION_MORTALITY compounded
            # every tick at scale=0 can drain culture_biomass to 0, and
            # _grow_culture()'s logistic growth is proportional to current
            # biomass (b * (1 - b/k)) - at b=0 it can NEVER grow again, no
            # matter how healthy viability gets (permanent, irreversible
            # extinction, verified live this session after a 1500-tick
            # fusarium-shutdown). A real backup culture should be able to
            # restart an extinct population.
            self.culture_biomass = max(self.culture_biomass, CULTURE_INOCULUM)
        elif self.viability_backup < BACKUP_INITIAL_VIABILITY:
            self.viability_backup = min(BACKUP_INITIAL_VIABILITY,
                                         self.viability_backup + BACKUP_REGEN_PER_TICK)

    def trigger_shutdown(self, sim_id, duration, intensity="SEVERE_MALF"):
        """Forces a total shutdown of Fusarium_Fermenter (F2) to start
        NOW, for `duration` ticks - all-or-nothing, same as
        FilterCompressor.trigger_storm (Fusarium_Fermenter is a plain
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
            # See the comment in __init__ - not a single set_flow while
            # this lasts, not even on producers/Biomass or producers/CO2
            # (BioSim already zeroes those on its own; touching them here
            # is what corrupts initialFlowRates). Climate control DOES keep
            # running (a separate XML module, Fusarium_Fermenter_Climate,
            # unaffected by this fault).
            climate_power = self._update_climate(sim_id, state)
            self.total_power_consumed += climate_power
            self._grow_culture(0.0)
            self._update_viability(0.0)
            return 0.0

        climate_power = self._update_climate(sim_id, state)
        efficiency = self._temperature_efficiency()

        substrate_available = state["modules"]["Cupriavidus_Biomass_Store"]["properties"]["currentLevel"]
        acetate_available = state["modules"]["Acetate_Store"]["properties"]["currentLevel"]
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
        # used by every other module in this project. Acetato deliberately
        # does NOT enter here (see block below): Acetate_Store starts empty
        # and takes a while to fill (only fed by F1's harvests), so folding
        # it into this same scale would strangle ALL of F2's production for
        # lack of a resource that's only secondary - exactly the bug caught
        # while writing this change's integration test.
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

        # Acetate: SECONDARY, NON-blocking carbon source - its own scale,
        # independent of the main path, limited by its own availability and
        # by whatever O2 is left over after serving the main substrate
        # (never requests more O2 than what's left over, so as not to
        # exceed o2_available combined).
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

        # PHB: TERTIARY carbon source, same independent pattern as acetate -
        # its own scale, limited by its own availability and by whatever O2
        # is left over after the main substrate + acetate (never requests
        # more O2 than what's left over, so as not to exceed o2_available
        # combined). Deliberately small (see PHB_PER_KG) so it doesn't
        # compete with what BioinkProcessing_Centrifuge needs from the same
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

        # The glyoxylate cycle (via acetate) is less efficient than the main
        # route from Biomasa_F1, and depolymerizing PHB even less so - see
        # YIELD_BIOMASS_ACETATE/CO2_PER_KG_ACETATE and
        # YIELD_BIOMASS_PHB/CO2_PER_KG_PHB above.
        biomass_produced = (substrate_actual * YIELD_BIOMASS + acetate_actual * YIELD_BIOMASS_ACETATE
                             + phb_actual * YIELD_BIOMASS_PHB)
        co2_produced = (substrate_actual * CO2_PER_KG_SUBSTRATE + acetate_actual * CO2_PER_KG_ACETATE
                         + phb_actual * CO2_PER_KG_PHB)

        # Culture growth/viability stay tied only to the MAIN substrate's
        # scale - acetate contributes extra production without being
        # necessary for the culture's survival/growth, consistent with
        # being a secondary/complementary source.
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

        # Acetate: secondary carbon source (see module docstring) - only
        # consumers/DryWaste, no producers/DryWaste (F2 doesn't generate any
        # solid waste of its own, it only metabolizes F1's acetate).
        set_flow(sim_id, MODULE, "consumers/DryWaste", acetate_actual)

        # PHB: tertiary carbon source (see module docstring) - only
        # consumers/Food (PHB_Store is Food-type), no producers/Food: F2
        # doesn't generate anything Food-type, it only consumes PHB as a
        # marginal carbon source.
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
