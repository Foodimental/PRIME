# src/modulos/co2_capturer.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer, trigger_co2_capturer_fault, end_co2_capturer_fault

MODULE = "captador_CO2_marciano"

# airConsumer/airProducer/CO2Producer are always left fully open in the XML
# because BioSim's REST API doesn't allow reconfiguring them live (see the
# comment in the XML). The only connector actually controllable via set_flow
# is consumers/Power, and BioSim's engine (VCCRLinear.gatherCO2) derives the
# processed air and captured CO2 from the power consumed, so this whole
# class boils down to deciding, tick by tick, how much power to request.
#
# Output goes to CO2_Comprimido_Store (a raw buffer), not directly to
# CO2_Store - see FilterCompressor (src/modulos/filter_compressor.py) for
# the filtering/compression stage downstream, which is also where dust
# storms are modeled now (a clogged filter is a better fit than the intake
# itself).

DEGRADATION_PER_ACTIVE_TICK = 0.01
MIN_EFFICIENCY = 0.3


class CO2Capturer:
    """Stateful controller for the captador_CO2_marciano VCCR: demand-based
    control from the CO2_Comprimido_Store buffer level (the store it feeds
    directly - not the final CO2_Store, so it backs off once its own output
    buffer is filling up instead of overflowing it while FilterCompressor
    catches up), filter degradation from Martian dust (with manual or
    rule-based cleaning), emergency mode, a triggerable graded VCCR fault
    (see trigger_fault/src/modulos/malfunctions.py), and accumulated
    production metrics."""

    NAME = "co2_capturer"

    def __init__(self, max_power=1000.0, min_threshold=5000.0,
                 max_threshold=80000.0, critical_threshold=1000.0,
                 filter_cleaning_threshold=None, max_ticks_without_cleaning=None,
                 auto_cleaning=False):
        self.max_power = max_power
        self.min_threshold = min_threshold
        self.max_threshold = max_threshold
        self.critical_threshold = critical_threshold

        self.filter_efficiency = 1.0
        self.ticks_since_cleaning = 0
        # reusable cleaning rule: by efficiency threshold, by age, or both.
        # If auto_cleaning=True, apply() runs it on its own; otherwise the
        # orchestrator can query needs_cleaning() and decide when (e.g. as a
        # crew task in its own loop).
        self.filter_cleaning_threshold = filter_cleaning_threshold
        self.max_ticks_without_cleaning = max_ticks_without_cleaning
        self.auto_cleaning = auto_cleaning

        self.total_co2_captured = 0.0
        self.active_ticks = 0
        self.emergency_mode = False

        # VCCR fault (see malfunctions.trigger_co2_capturer_fault): unlike
        # FilterCompressor's dust storm, BioSim's VCCR malfunction handling
        # never zeroes this module's connector flow rates (verified in the
        # Java source - VCCRLinear.performMalfunctions()/gatherPower() only
        # scale an internal operationalEfficiency), so apply() keeps calling
        # set_flow normally while _vccr_fault is active - the opposite
        # discipline from the storm.
        self._vccr_fault = FaultTimer()

    def clean_filter(self):
        """Crew action: restores the filter to maximum efficiency. BioSim
        has no usable crew activity for this (RepairActivity/
        CrewGroup.scheduleRepair exist in the engine but are dead code:
        nothing invokes them, they aren't declarable from the XML, and
        repairModule() repairs the CrewGroup instead of the named module
        anyway), so it's modeled as plain Python state."""
        self.filter_efficiency = 1.0
        self.ticks_since_cleaning = 0

    def needs_cleaning(self):
        """True if, per the configured rule (filter_cleaning_threshold
        and/or max_ticks_without_cleaning), the filter should be cleaned
        now. Usable both when auto_cleaning=True (apply() queries it on its
        own) and if you'd rather query it yourself from your own loop and
        decide when to clean (e.g. only if crew is free that tick)."""
        if self.filter_cleaning_threshold is not None and self.filter_efficiency <= self.filter_cleaning_threshold:
            return True
        if self.max_ticks_without_cleaning is not None and self.ticks_since_cleaning >= self.max_ticks_without_cleaning:
            return True
        return False

    def _degrade_filter(self, active):
        if active:
            self.ticks_since_cleaning += 1
            self.filter_efficiency = max(MIN_EFFICIENCY, self.filter_efficiency - DEGRADATION_PER_ACTIVE_TICK)

    def trigger_fault(self, sim_id, duration, intensity="MEDIUM_MALF"):
        """Forces a VCCR fault on captador_CO2_marciano to start NOW, for
        `duration` ticks - graded efficiency loss (0.75/0.25/0.0 for
        LOW/MEDIUM/SEVERE), auto-cleared when the window closes (see
        _vccr_fault, FaultTimer). Unlike FilterCompressor.trigger_storm,
        apply() keeps calling set_flow normally the whole time - see the
        _vccr_fault comment in __init__."""
        trigger_co2_capturer_fault(sim_id, intensity)
        self._vccr_fault.start(duration)

    def _demand_power(self, buffer_level):
        if buffer_level < self.min_threshold:
            return self.max_power
        elif buffer_level > self.max_threshold:
            return 0.0
        else:
            return self.max_power * (1 - buffer_level / self.max_threshold)

    def apply(self, sim_id, state):
        """Decides this tick's power from the current state and sends it to
        BioSim. Call BEFORE advance_tick. Returns the requested power."""
        if self._vccr_fault.tick():
            end_co2_capturer_fault(sim_id)

        if self.auto_cleaning and self.needs_cleaning():
            self.clean_filter()

        buffer_level = state["modules"]["CO2_Comprimido_Store"]["properties"]["currentLevel"]
        self.emergency_mode = buffer_level < self.critical_threshold

        if self.emergency_mode:
            # emergency mode ignores a dirty filter, requesting 100% power
            power = self.max_power
        else:
            power = self._demand_power(buffer_level) * self.filter_efficiency

        self._degrade_filter(active=power > 0)
        set_flow(sim_id, MODULE, "consumers/Power", power)
        return power

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the CO2 actually captured this tick."""
        co2_produced = read_actual_flow(state, MODULE, "producers", "CO2")
        self.total_co2_captured += co2_produced
        if co2_produced > 0:
            self.active_ticks += 1
        return co2_produced

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "co2_cap": self.total_co2_captured,
            "filt_eff": self.filter_efficiency,
            "emerg": self.emergency_mode,
            "fault": self._vccr_fault.active,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
