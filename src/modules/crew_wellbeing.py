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
    BioSim computes.

    power_backup/water_backup are optional: passed so that whenever the
    printer has produced nothing yet (total_food_produced == 0 - always true
    in --baseline, since the ISRU chain never ticks there, but also true
    during ISRU's own ramp-up), reserve_risk falls back to two signals that
    DO move under the modules --baseline keeps active (capturer/compressor/
    power_backup/water_backup) instead of pinning at its worst-case value
    regardless of which fault is injected - see record_result()."""

    NAME = "crew_wellbeing"

    def __init__(self, printer, power_backup=None, water_backup=None):
        self.printer = printer
        self.power_backup = power_backup
        self.water_backup = water_backup
        self.self_sufficiency_ratio = 0.0
        self.risk = 0.0
        self._initial_food_level = None
        self._ticks = 0
        self._backup_active_ticks = 0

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
        current_food_level = metrics["food"]
        if self._initial_food_level is None:
            self._initial_food_level = current_food_level

        self._ticks += 1
        if (self.power_backup is not None and self.power_backup.backup_active) or \
                (self.water_backup is not None and self.water_backup.backup_active):
            self._backup_active_ticks += 1

        self.self_sufficiency_ratio = (
            food_produced_total / food_consumed_total if food_consumed_total else 0.0
        )
        if food_produced_total:
            reserve_risk = max(0.0, 1 - self.self_sufficiency_ratio)
        else:
            # No local production yet to measure a margin against (always the
            # case in --baseline): use how much of the initial Earth food
            # reserve is left and how often life-support had to lean on its
            # backup stores instead - both genuinely respond to faults that
            # hit the modules --baseline keeps active, unlike a ratio that's
            # structurally 0/0 whenever the printer never ticks.
            reserve_depletion = (
                max(0.0, 1 - current_food_level / self._initial_food_level)
                if self._initial_food_level else 0.0
            )
            backup_stress = self._backup_active_ticks / self._ticks if self._ticks else 0.0
            reserve_risk = 0.5 * min(1.0, reserve_depletion) + 0.5 * backup_stress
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
