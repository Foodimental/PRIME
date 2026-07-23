# src/modules/bioink_blend.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE_INSITU = "BioinkProcessing_Blend_Insitu"
MODULE_EARTH = "BioinkProcessing_Blend_Earth"

# Second stage of the bioink pipeline (see src/modules/bioink_processing.py
# for the first): takes the in-situ fraction, already concentrated and heat-
# treated (Insitu_Bioink_Store), and blends it with the imported Earth
# fraction (Earth_Bioink_Store, includes MINESA) - a pre-positioned stock
# loaded in full at mission start, with no periodic resupply (an Earth-Mars
# shipment isn't a daily/weekly drip, see the comment in the XML), then
# homogenizes and degasses the result into Final_Bioink_Store. A separate
# class from BioinkProcessing (not just a different XML stage - see the
# comment there about the one-biomassConsumer/biomassProducer-per-Injector
# limit - but also independent control: it can keep blending with whatever
# is already in Insitu_Bioink_Store's buffer even while the centrifuging
# stage is paused).
#
# TWO real Injectors in parallel (Blend_Insitu and Blend_Earth), not one:
# ResourceMover pairs producer<->consumer of the SAME type within the SAME
# module and can't combine two consumers into one producer (see the
# extensive comment in the XML, next to these two Injectors) - a single
# Injector with two biomassConsumers (insitu + earth) and one
# biomassProducer would only push what ONE of the two collected, not the
# sum. Each Injector here is a genuine pass-through Biomass->Biomass (same
# type on both sides), and both write to Final_Bioink_Store, which sums
# their contributions the same way Food_Store already sums
# FreezeDried_Food_Injector + Printer3D_Injector.
#
# `bioink_quality` combines the viscosity (a property of HOW the in-situ
# blend was centrifuged, only known at that stage) with the in-situ/earth
# nutritional ratio (a property of THIS stage) - which is why this module
# holds a reference to its upstream BioinkProcessing and reads its
# .viscosity every tick, instead of recomputing it here.

RATIO_INSITU_TARGET = 0.60
RATIO_EARTH_TARGET = 1 - RATIO_INSITU_TARGET
EARTH_CRITICAL_THRESHOLD = 50.0  # kg/food-units; below this, emergency mode
EMERGENCY_RATIO_INSITU = 0.90     # in an emergency, the in-situ fraction is prioritized over the scarce Earth one

MAX_BLEND_THROUGHPUT = 25.0     # kg blended / tick at maximum capacity
POWER_PER_KG_BLEND = 3.0        # W / kg blended (blending + homogenizing + degassing)
DEGAS_LOSS_FRACTION = 0.03       # fraction of blended mass lost while degassing


class BioinkBlend:
    """Controls BioinkProcessing_Blend: combines Insitu_Bioink_Store with
    Earth_Bioink_Store respecting the target ratio (60/40), enters emergency
    mode (more weight on the in-situ fraction) if the Earth reserve is
    critical, homogenizes/degasses into Final_Bioink_Store, and derives
    bioink_quality by combining the centrifuging stage's viscosity (see
    BioinkProcessing) with the nutritional ratio actually reached."""

    NAME = "bioink_blend"

    def __init__(self, bioink_processing):
        self.bioink_processing = bioink_processing

        self.insitu_ratio = RATIO_INSITU_TARGET
        self.earth_ratio = RATIO_EARTH_TARGET
        self.bioink_quality = 1.0
        self.emergency_mode = False

        self.total_bioink_produced = 0.0

    def _blend_earth(self, insitu_available, earth_available, power_available, insitu_ratio_target):
        """Combines Insitu_Bioink_Store with Earth_Bioink_Store (includes
        MINESA) respecting the target ratio (adjusted in an emergency);
        scales by availability and power. Returns the real amount of each
        fraction, the power used, and the resulting blended mass."""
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
        """Degasses the final blend (loss of volatiles); returns the mass
        ready for Final_Bioink_Store."""
        return blended_mass * (1 - DEGAS_LOSS_FRACTION)

    def apply(self, sim_id, state):
        """Decides this stage's flow from the current state, sends it to
        BioSim (to the two real Injectors in parallel, see
        MODULE_INSITU/MODULE_EARTH above), and updates ratios/quality. Call
        BEFORE advance_tick (and after BioinkProcessing.apply() in the same
        tick, so .viscosity is already up to date)."""
        insitu_available = state["modules"]["Insitu_Bioink_Store"]["properties"]["currentLevel"]
        earth_available = state["modules"]["Earth_Bioink_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]

        self.emergency_mode = earth_available < EARTH_CRITICAL_THRESHOLD
        insitu_ratio_target = EMERGENCY_RATIO_INSITU if self.emergency_mode else RATIO_INSITU_TARGET

        insitu_actual, earth_actual, power_actual, blended_mass = self._blend_earth(
            insitu_available, earth_available, power_available, insitu_ratio_target)
        # Each Injector applies its own share of the degassing loss, on its
        # own fraction of the mass - equivalent to degassing the already-
        # combined blend, but without having to actually combine it inside
        # BioSim (which is exactly what ResourceMover can't do).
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
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the final bioink produced (sum of the two
        parallel Injectors, both write to Final_Bioink_Store)."""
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
