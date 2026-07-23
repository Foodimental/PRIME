# src/modulos/bioink_processing.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer

MODULE = "BioinkProcessing_Centrifuge"

# First stage of the bioink pipeline: concentrates Biomasa_F2 (Fusarium's
# fibrous mycoprotein) together with Cupriavidus's PHB (binder/viscosity) into
# the in-situ fraction, recovering grey water during centrifuging. The second
# stage (blending with the Earth fraction + homogenizing) is a separate
# class, see src/modulos/bioink_blend.py - a BioSim Injector can only have
# ONE biomassConsumer and ONE biomassProducer (maxOccurs="1" in
# Framework.xsd), and Insitu_Bioink_Store needs to be both this stage's
# output and the next stage's input, so it didn't fit in a single module
# (same pattern as martian_CO2_capturer -> CO2_Compressed_Store ->
# FilterCompressor_Injector).
#
# The design's "4 internal steps" split 2+2: _centrifuge/_heat_treat live
# here (produce Insitu_Bioink_Store); _blend_earth/_homogenize live in
# BioinkBlend (produce Final_Bioink_Store).

# MAX_BIOMASS_THROUGHPUT and PROCESSING_PAUSE_THRESHOLD were originally
# calibrated without accounting for Fusarium's (F2) real production pace:
# measured over a long run with the rest of the chain, Fusarium_Biomass_Store
# grows steadily at only ~0.33 kg/tick. With the original THROUGHPUT
# (20/tick, ~60x faster) the centrifuge would drain any accumulation past the
# pause threshold (5kg) in one shot and go straight back to paused - the same
# "all or nothing" pattern as FreezeDried_Food_Injector with maxFlowRates=50
# (see the XML). Observed result: processing_paused=True practically the
# whole time, Insitu_Bioink_Store always at 0 - the real bottleneck of the
# entire F1->F2->bioink->printer chain. Lowered to a pace that matches F2's
# real production, with enough headroom to process once there's some
# reserve, without draining it again in a single tick.
MAX_BIOMASS_THROUGHPUT = 1.0     # kg Biomasa_F2 processed / tick at maximum capacity
PHB_RATIO_TARGET = 0.35          # kg PHB blended / kg Biomasa_F2 in the ideal recipe (binder)
PROCESS_WATER_PER_KG = 0.05      # L grey water consumed / kg Biomasa_F2 processed (suspension/washing)
RECOVERY_WATER_FRACTION = 1.3    # L grey water recovered / kg Biomasa_F2 processed (net positive dehydration)
POWER_PER_KG_CENTRIFUGE = 5.0    # W / kg processed (centrifuging + heat treatment)
MASS_LOSS_THERMAL = 0.05         # fraction of concentrated mass lost during heat treatment (moisture)
INSITU_YIELD = 1 - MASS_LOSS_THERMAL

PROCESSING_PAUSE_THRESHOLD = 0.5  # kg; if Biomasa_F2_Store drops below this, centrifuging pauses

VISCOSITY_TARGET_PHB_RATIO = PHB_RATIO_TARGET  # viscosity=1 once incorporated PHB reaches the target recipe
VISCOSITY_SMOOTHING = 0.2                       # exponential smoothing, same style as _update_climate in the fermenters


class BioinkProcessing:
    """Controls BioinkProcessing_Centrifuge: concentrates Biomasa_F2 + PHB
    into the in-situ fraction (Insitu_Bioink_Store), recovering grey water.
    Pauses processing if Biomasa_F2_Store is below a threshold, and derives
    `viscosity` from the PHB/(PHB+protein) ratio actually incorporated each
    tick - BioinkBlend (the next stage) reads this property to compute its
    own quality metric. Also supports a triggerable sterilization fault (see
    trigger_under_sterilization) that caps viscosity for a window of ticks."""

    NAME = "bioink_processing"

    def __init__(self):
        self.viscosity = 1.0
        self.processing_paused = False

        self.total_water_recovered = 0.0
        self.total_insitu_produced = 0.0

        # Sterilization fault (see trigger_under_sterilization): heat
        # treatment exists to "inactivate microorganisms" (see
        # _heat_treat) - a fault here (insufficient heater, short exposure
        # time) leaves the batch poorly sterilized, modeled as a temporary
        # CEILING on viscosity instead of touching INSITU_YIELD: viscosity
        # is what downstream logic actually reads
        # (BioinkBlend.bioink_quality and Printer3D's eligibility/fidelity
        # filter) - degrading only the quantity (INSITU_YIELD) wouldn't
        # move that logic at all.
        self.viscosity_fault_ceiling = None
        self._sterilization_fault = FaultTimer()

    def trigger_under_sterilization(self, duration, ceiling=0.30):
        """Forces a sterilization fault for `duration` ticks: viscosity gets
        capped at `ceiling` (0.30 by default, below the catalog's highest
        viscosity_min, 0.65 - see INITIAL_CATALOG in printer_3d.py, so any
        dish requiring that much becomes ineligible while it's active).
        Self-clears once the window expires (see apply()); nothing needs to
        be called to end it."""
        self.viscosity_fault_ceiling = ceiling
        self._sterilization_fault.start(duration)

    def _centrifuge(self, f2_available, phb_available, water_available, power_available):
        """Concentrates Biomasa_F2 (mycoprotein) together with PHB_Store
        (binder), recovering grey water in the process. Returns the real
        amounts consumed/recovered and the resulting concentrated mass
        (still not heat-treated)."""
        f2_target = MAX_BIOMASS_THROUGHPUT
        phb_target = f2_target * PHB_RATIO_TARGET
        water_target = f2_target * PROCESS_WATER_PER_KG
        power_target = f2_target * POWER_PER_KG_CENTRIFUGE

        scale = 1.0
        for available, target in (
            (f2_available, f2_target), (phb_available, phb_target),
            (water_available, water_target), (power_available, power_target),
        ):
            if target > 0:
                scale = min(scale, available / target)
        scale = max(0.0, min(1.0, scale))

        f2_actual = f2_target * scale
        phb_actual = phb_target * scale
        water_actual = water_target * scale
        power_actual = power_target * scale
        water_recovered = f2_actual * RECOVERY_WATER_FRACTION
        concentrated_mass = f2_actual + phb_actual

        return f2_actual, phb_actual, water_actual, water_recovered, power_actual, concentrated_mass

    def _heat_treat(self, f2_actual):
        """Inactivates microorganisms and evaporates a fraction of moisture
        from the concentrated Biomasa_F2; returns the mass ready for
        Insitu_Bioink_Store.

        Takes only f2_actual, not concentrated_mass (f2_actual+phb_actual):
        Insitu_Bioink_Store is Biomass, and its biomassProducer only pairs
        with the module's real biomassConsumer (consumers/Biomass ->
        Fusarium_Biomass_Store, same type) - ResourceMover pushes exactly
        what that consumer collected (f2_actual), never the sum with the PHB
        collected via consumers/Food (verified, the same limitation that
        forced BioinkProcessing_Blend to split into two Injectors, see that
        module). The PHB consumed (phb_actual) is still real - it drains
        PHB_Store and feeds the viscosity calculation below - but its mass
        doesn't contribute to Insitu_Bioink_Store; it's lost like the rest
        of the binder during centrifuging."""
        return f2_actual * INSITU_YIELD

    def apply(self, sim_id, state):
        """Decides this stage's flow from the current state, sends it to
        BioSim, and updates viscosity. Call BEFORE advance_tick."""
        f2_available = state["modules"]["Fusarium_Biomass_Store"]["properties"]["currentLevel"]
        phb_available = state["modules"]["PHB_Store"]["properties"]["currentLevel"]
        water_available = state["modules"]["Grey_Water_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]

        self.processing_paused = f2_available < PROCESSING_PAUSE_THRESHOLD
        if self.processing_paused:
            f2_actual = phb_actual = water_actual = water_recovered = power_actual = 0.0
            insitu_output = 0.0
        else:
            (f2_actual, phb_actual, water_actual, water_recovered,
             power_actual, concentrated_mass) = self._centrifuge(
                f2_available, phb_available, water_available, power_available)
            insitu_output = self._heat_treat(f2_actual)

        phb_fraction = phb_actual / (f2_actual + phb_actual) if (f2_actual + phb_actual) > 0 else None
        if phb_fraction is not None:
            target_visc = min(1.0, phb_fraction / VISCOSITY_TARGET_PHB_RATIO)
            self.viscosity += (target_visc - self.viscosity) * VISCOSITY_SMOOTHING

        if self._sterilization_fault.tick():
            self.viscosity_fault_ceiling = None
        if self.viscosity_fault_ceiling is not None:
            self.viscosity = min(self.viscosity, self.viscosity_fault_ceiling)

        self.total_water_recovered += water_recovered

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/Biomass", f2_actual)
        set_flow(sim_id, MODULE, "consumers/Food", phb_actual)
        set_flow(sim_id, MODULE, "consumers/GreyWater", water_actual)
        set_flow(sim_id, MODULE, "producers/GreyWater", water_recovered)
        set_flow(sim_id, MODULE, "producers/Biomass", insitu_output)

        return power_actual

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the in-situ bioink produced."""
        insitu_out = read_actual_flow(state, MODULE, "producers", "Biomass")
        self.total_insitu_produced += insitu_out
        return insitu_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "visc": self.viscosity,
            "paused": self.processing_paused,
            "insitu_out": self.total_insitu_produced,
            "water_rec": self.total_water_recovered,
            "steril": self._sterilization_fault.active,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
