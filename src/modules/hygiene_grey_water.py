# src/modules/hygiene_grey_water.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Hygiene_GreyWater_Injector"

# Compensates a real limitation of BioSim's engine (verified in
# CrewPerson.java, the real server): calculateGreyWaterProduced() derives
# each crew member's grey water ONLY from calculateCleanWaterNeeded() (fixed,
# 0.1667 L/tick/person, independent of activity), *0.5375 -> ~0.09
# L/tick/person - only ~1.34 L/tick for 15 crew, completely ignoring real
# hygiene water (showers, handwashing, laundry), which in a real habitat is
# the biggest source of grey water. That leaves a structural deficit of
# ~-27 L/tick against what WaterRS x8 + BiomassPS + the fermenters consume -
# already present BEFORE adding any food module from this session (confirmed
# by comparing against a reference simulation with only
# martian_CO2_capturer + FilterCompressor + Cupriavidus_Fermenter).
#
# IMPORTANT (found while validating live): potable water has its OWN deficit
# of the same kind. WaterRS x8 only produces ~22 L/tick real total (its flow
# is fixed internally, see the XML) against real crew+OGS consumption of
# ~5 L/tick (CrewPerson also underestimates real consumption, same reason) -
# the real potable surplus is only ~17 L/tick, not the ~50-95 L/tick the XML
# would suggest. This module's first version drew hygiene's grey water
# entirely from potable water (35 L/tick, more than that whole surplus),
# which fixed Grey_Water_Store but dumped the deficit onto
# Potable_Water_Store instead. That's why potable consumption and grey water
# production are DECOUPLED here: only a symbolic fraction of potable is
# consumed (comfortably within the real surplus) and grey water is produced
# above that - not strictly mass-conservative, but neither is WaterRS in this
# same project (its potableWaterProducer isn't tied 1:1 to what it actually
# manages to draw from its consumers), so this follows the same
# compensation precedent already accepted here for this class of engine
# limitation.

POTABLE_WATER_TARGET = 5.0        # L/tick, within potable's real measured surplus (~17/tick)
HYGIENE_GREY_WATER_TARGET = 30.0  # L/tick, above the measured grey water deficit (~27/tick)
POWER_PER_TICK = 200.0  # W, hygiene systems' pumps/heater


class HygieneGreyWater:
    """Controls Hygiene_GreyWater_Injector: produces hygiene grey water
    continuously (not tied 1:1 to the potable water it consumes, see the
    module docstring) - compensates for CrewPerson (BioSim's engine) only
    modeling grey water from drinking consumption, not hygiene."""

    NAME = "hygiene_grey_water"

    def __init__(self, potable_target=POTABLE_WATER_TARGET, grey_target=HYGIENE_GREY_WATER_TARGET):
        self.potable_target = potable_target
        self.grey_target = grey_target

        self.total_grey_water_produced = 0.0
        self.total_potable_consumed = 0.0

        # CURRENT levels of the two recycling stores (not cumulative like
        # total_grey_water_produced/total_potable_consumed above) - kept
        # explicitly so the report's chart shows the store's real level
        # alongside the produced/consumed flow, making the recycling itself
        # visible (grey water rising while potable stays stable, not just
        # "how much has been produced in total").
        self.grey_water_level = 0.0
        self.potable_water_level = 0.0

    def apply(self, sim_id, state):
        """Decides this tick's flow from the available potable water and
        sends it to BioSim. Call BEFORE advance_tick."""
        potable_available = state["modules"]["Potable_Water_Store"]["properties"]["currentLevel"]
        self.potable_water_level = potable_available
        self.grey_water_level = state["modules"]["Grey_Water_Store"]["properties"]["currentLevel"]

        scale = min(1.0, potable_available / self.potable_target) if self.potable_target > 0 else 0.0
        potable_actual = self.potable_target * max(0.0, scale)

        set_flow(sim_id, MODULE, "consumers/Power", POWER_PER_TICK)
        set_flow(sim_id, MODULE, "consumers/PotableWater", potable_actual)
        # greyWaterConsumer is a pure dummy (see GreyWater_Hygiene_Input_Store
        # in the XML) - the real greyWaterProducer is what closes the
        # deficit, and it isn't tied to potable_actual above (see the module
        # docstring).
        set_flow(sim_id, MODULE, "consumers/GreyWater", self.grey_target)
        set_flow(sim_id, MODULE, "producers/GreyWater", self.grey_target)

        return self.grey_target

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the grey water actually produced."""
        grey_out = read_actual_flow(state, MODULE, "producers", "GreyWater")
        potable_out = read_actual_flow(state, MODULE, "consumers", "PotableWater")
        self.total_grey_water_produced += grey_out
        self.total_potable_consumed += potable_out
        return grey_out

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "grey_prod": self.total_grey_water_produced,
            "potable_used": self.total_potable_consumed,
            "grey_lvl": self.grey_water_level,
            "potable_lvl": self.potable_water_level,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
