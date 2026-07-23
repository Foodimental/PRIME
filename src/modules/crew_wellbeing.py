# src/modules/crew_wellbeing.py
from ..biosim_client import read_metrics
from ..reporting import format_repr

# Purely derived module (no BioSim connectors, never calls set_flow): brings
# together, under its own name, metrics that already exist elsewhere (diet
# fidelity/diversity/acceptability, computed in Printer3D) and adds a new
# "risk" index - a simple, documented Python model, NOT something BioSim
# simulates.
#
# Verified this session before writing this: CrewProductivitySensor and each
# CrewPerson's caloriesConsumed/potableWaterConsumed fields are fixed
# formulas tied to the scheduled activity timetable (sleep/mission/
# exercise...), completely disconnected from whether Food_Store/
# Potable_Water_Store actually have anything real to offer - confirmed by
# running a baseline (no ISRU chain) and the full system with very different
# food levels and comparing those fields: they came out identical in both
# cases. That's why `risk` doesn't use any native CrewPerson signal - it's
# built from just two signals that DO genuinely respond to what our system
# does: how much of the crew's real consumption local production covers
# (self-sufficiency ratio), and how varied/faithful the printed diet is
# (Printer3D's crew_acceptability, already tied to real literature on
# dietary monotony in long-duration missions).

RESERVE_WEIGHT = 0.6   # weight of the self-sufficiency deficit in the risk score
DIET_WEIGHT = 0.4     # weight of printed-diet monotony/poor fidelity in the risk score


class CrewWellbeing:
    """Aggregates diet fidelity/diversity/acceptability (already computed in
    Printer3D, only read here) and derives a 0-100% risk index combining how
    much of the crew's real consumption local production covers with the
    printed diet's monotony - our own transparent model, not a measure
    BioSim computes."""

    NAME = "crew_wellbeing"

    def __init__(self, printer):
        self.printer = printer
        self.self_sufficiency_ratio = 0.0
        self.risk = 0.0

    def apply(self, sim_id, state):
        """No BioSim connectors to set here - this module is purely
        derived, but keeps the same apply()/record_result() shape as every
        other module so it fits into simulation.py's loop with no special
        cases."""
        return 0.0

    def record_result(self, state):
        """Recomputes the risk index from the already-advanced state.
        Returns the current risk (0-100%)."""
        metrics = read_metrics(state)
        # food_actual already arrives accumulated since mission start (see
        # the extensive comment in mission_row, reporting.py) - no need to
        # accumulate it here.
        food_consumed_total = metrics["food_actual"]
        food_produced_total = self.printer.total_food_produced

        self.self_sufficiency_ratio = (
            food_produced_total / food_consumed_total if food_consumed_total else 0.0
        )
        reserve_risk = max(0.0, 1 - self.self_sufficiency_ratio)
        diet_risk = 1 - self.printer.crew_acceptability()

        self.risk = 100 * (RESERVE_WEIGHT * reserve_risk + DIET_WEIGHT * diet_risk)
        return self.risk

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side. fidel_med/
        divers/accept reuse the same keys as Printer3D (same concept, see
        COLUMN_LEGEND) - here they're just re-exposed grouped together with
        the derived risk."""
        return {
            "fidel_med": self.printer.accumulated_fidelity,
            "divers": self.printer.menu_diversity(),
            "accept": self.printer.crew_acceptability(),
            "selfsuf": self.self_sufficiency_ratio * 100,
            "risk": self.risk,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
