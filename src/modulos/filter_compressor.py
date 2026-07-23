# src/modulos/filter_compressor.py
import random

from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import trigger_filter_compressor_dust_storm, end_filter_compressor_dust_storm

MODULE = "FilterCompressor_Injector"

# FilterCompressor_Injector is a plain Injector (ResourceMover), NOT a VCCR:
# BioSim does not link power<->CO2 automatically here the way VCCRLinear does
# for the captador. Its CO2Consumer/CO2Producer pass through whatever was
# actually gathered on the consumer side, capped independently by each
# side's own desired/max flow rate (see ResourceMover.getAndPushResources in
# the server source) - so this class computes the whole gas-processing
# physics itself and drives all three connectors (Power, CO2 in, CO2 out)
# every tick.
#
# The intake/output gap we set between CO2Consumer and CO2Producer desired
# flow rates IS the loss mechanism: BioSim silently drops whatever isn't
# forwarded, so no separate waste store is needed to model impurities or
# compressor losses - they're purely tracked as Python-side metrics.

CO2_PER_WATT = 5.0  # mol of raw CO2 pulled from the buffer per watt per tick

FILTER_DEGRADATION_PER_ACTIVE_TICK = 0.01
MIN_FILTER_EFFICIENCY = 0.3

COMPRESSOR_DEGRADATION_PER_ACTIVE_TICK = 0.005
MIN_COMPRESSOR_EFFICIENCY = 0.3

NOMINAL_TEMPERATURE = 20.0
HEATING_PER_ACTIVE_TICK = 3.0
COOLING_PER_TICK = 2.0
MAX_SAFE_TEMPERATURE = 60.0
OVERHEAT_PENALTY_PER_DEGREE = 0.02

BASE_OUTPUT_PRESSURE = 100.0  # arbitrary units, at full efficiency

STORM_START_PROBABILITY = 0.01
STORM_DURATION_TICKS = (10, 40)
STORM_INTENSITY = "MEDIUM_MALF"  # irrelevant for an Injector: ANY intensity zeroes all its flows


class FilterCompressor:
    """Stateful controller for the FilterCompressor_Injector: pulls raw CO2
    from CO2_Compressed_Store, filters out dust/N2/Ar and compresses the
    clean gas into CO2_Store. Demand-based control from the buffer level
    (inverted vs. CO2Capturer: the fuller the buffer, the harder it runs),
    two independent wear subsystems - the filter clogging with Martian dust
    and the compressor wearing out mechanically plus heat build-up - each
    with its own maintenance action and rule-based or automatic servicing,
    dust storms -random or scheduled- via a native BioSim malfunction (see
    src/modulos/malfunctions.py; on a plain Injector any malfunction zeroes
    ALL of its flows until cleared, there's no graded severity like on the
    VCCR-based CO2Capturer), emergency mode, and accumulated production
    metrics."""

    NAME = "filter_compressor"

    def __init__(self, max_power=2000.0, min_threshold=2000.0,
                 max_threshold=60000.0, critical_threshold=90000.0,
                 auto_storms=True,
                 filter_cleaning_threshold=None, max_ticks_without_filter_cleaning=None,
                 auto_filter_cleaning=False,
                 max_ticks_without_maintenance=None, auto_maintenance=False):
        self.max_power = max_power
        self.min_threshold = min_threshold
        self.max_threshold = max_threshold
        self.critical_threshold = critical_threshold

        self.filter_efficiency = 1.0
        self.ticks_since_filter_cleaning = 0
        self.filter_cleaning_threshold = filter_cleaning_threshold
        self.max_ticks_without_filter_cleaning = max_ticks_without_filter_cleaning
        self.auto_filter_cleaning = auto_filter_cleaning

        self.compressor_efficiency = 1.0
        self.ticks_since_maintenance = 0
        self.max_ticks_without_maintenance = max_ticks_without_maintenance
        self.auto_maintenance = auto_maintenance

        self.temperature = NOMINAL_TEMPERATURE
        self.output_pressure = 0.0

        self.auto_storms = auto_storms
        self.storm_active = False
        self._storm_ticks_remaining = 0

        self.total_co2_compressed = 0.0
        self.total_co2_lost = 0.0
        self.total_impurities_filtered = 0.0
        self.emergency_mode = False
        # ver el comentario en apply()/record_result() - se recalcula cada
        # apply(), este valor inicial (sin tope) solo importa si alguien
        # llama a record_result() antes que a apply() alguna vez.
        self._co2_store_headroom = float("inf")

    def clean_filter(self):
        """Crew action: restores the filter to maximum efficiency (dust/N2/Ar
        separation), same pattern as CO2Capturer.clean_filter()."""
        self.filter_efficiency = 1.0
        self.ticks_since_filter_cleaning = 0

    def needs_filter_cleaning(self):
        """True if, per the configured rule (filter_cleaning_threshold
        and/or max_ticks_without_filter_cleaning), the filter should be
        cleaned now. Usable both with auto_filter_cleaning=True (apply()
        queries it on its own) and by querying it yourself to decide when."""
        if self.filter_cleaning_threshold is not None and self.filter_efficiency <= self.filter_cleaning_threshold:
            return True
        if (self.max_ticks_without_filter_cleaning is not None
                and self.ticks_since_filter_cleaning >= self.max_ticks_without_filter_cleaning):
            return True
        return False

    def service_compressor(self):
        """Crew maintenance action: restores compressor efficiency and lets
        it cool back down to nominal temperature."""
        self.compressor_efficiency = 1.0
        self.ticks_since_maintenance = 0
        self.temperature = NOMINAL_TEMPERATURE

    def needs_maintenance(self):
        """True if, per max_ticks_without_maintenance, the compressor should
        be serviced now. Usable both with auto_maintenance=True (apply()
        queries it on its own) and by querying it yourself to decide when
        to service it (e.g. only if crew is free that tick)."""
        return (self.max_ticks_without_maintenance is not None
                and self.ticks_since_maintenance >= self.max_ticks_without_maintenance)

    def trigger_storm(self, sim_id, duration=None, intensity=STORM_INTENSITY):
        """Forces a dust storm to start NOW - independent of the random
        roll (works the same with auto_storms=True or False). `duration` in
        ticks; None uses a random value within STORM_DURATION_TICKS. On this
        Injector, ANY malfunction zeroes every flow until cleared - there is
        no graded severity, `intensity` only matters for the malfunction log."""
        if duration is None:
            duration = random.randint(*STORM_DURATION_TICKS)
        trigger_filter_compressor_dust_storm(sim_id, intensity)
        self._storm_ticks_remaining = duration
        self.storm_active = True

    def _update_storm(self, sim_id):
        # duration is tracked in Python: BioSim's native malfunction never
        # expires on its own (see trigger_immediate_malfunction), so it has
        # to be explicitly cleared when it's time to end it. Clearing it
        # restores this module's XML-declared initial flow rates (all 0),
        # which is fine since apply() re-asserts its own desired flows on
        # every tick anyway.
        if self._storm_ticks_remaining > 0:
            self._storm_ticks_remaining -= 1
            if self._storm_ticks_remaining == 0:
                end_filter_compressor_dust_storm(sim_id)
                self.storm_active = False
        elif self.auto_storms and random.random() < STORM_START_PROBABILITY:
            self._storm_ticks_remaining = random.randint(*STORM_DURATION_TICKS)
            trigger_filter_compressor_dust_storm(sim_id, STORM_INTENSITY)
            self.storm_active = True

    def _degrade_filter(self, active):
        if active:
            self.ticks_since_filter_cleaning += 1
            self.filter_efficiency = max(MIN_FILTER_EFFICIENCY,
                                          self.filter_efficiency - FILTER_DEGRADATION_PER_ACTIVE_TICK)

    def _wear_compressor(self, active):
        if active:
            self.ticks_since_maintenance += 1
            self.compressor_efficiency = max(MIN_COMPRESSOR_EFFICIENCY,
                                              self.compressor_efficiency - COMPRESSOR_DEGRADATION_PER_ACTIVE_TICK)

    def _update_temperature(self, active):
        if active:
            self.temperature += HEATING_PER_ACTIVE_TICK
        self.temperature = max(NOMINAL_TEMPERATURE, self.temperature - COOLING_PER_TICK)

    def _temperature_derate(self):
        if self.temperature <= MAX_SAFE_TEMPERATURE:
            return 1.0
        excess = self.temperature - MAX_SAFE_TEMPERATURE
        return max(0.0, 1.0 - excess * OVERHEAT_PENALTY_PER_DEGREE)

    def _demand_power(self, buffer_level):
        # inverted vs. CO2Capturer: the fuller the raw CO2 buffer, the
        # harder the compressor needs to run to keep up and avoid backing
        # the captador up
        if buffer_level > self.max_threshold:
            return self.max_power
        elif buffer_level < self.min_threshold:
            return 0.0
        else:
            return self.max_power * (buffer_level / self.max_threshold)

    def apply(self, sim_id, state):
        """Decides this tick's power/intake/output from the current buffer
        level and sends them to BioSim. Call BEFORE advance_tick. Returns
        the requested power (a dust storm, if active, is applied by BioSim
        on its own by zeroing every flow on this module - see
        record_result)."""
        buffer_level = state["modules"]["CO2_Compressed_Store"]["properties"]["currentLevel"]
        self.emergency_mode = buffer_level > self.critical_threshold

        # CO2_Store es pequeno a proposito (ver el comentario junto a su
        # declaracion en el XML) y se satura constantemente en operacion
        # normal - BioSim reporta en actualFlowRates lo que este modulo
        # INTENTA empujar, no lo que realmente cupo en el store de destino
        # (verificado en vivo: forzando 10000/tick contra un store de
        # capacidad 1000 ya lleno, actualFlowRates sigue devolviendo 10000
        # cada tick indefinidamente). Sin este tope, total_co2_compressed
        # crece sin limite fisico ninguno (cientos de miles en pocos
        # cientos de ticks) - se guarda aqui el hueco real disponible ANTES
        # de este tick para capar el accounting en record_result().
        co2_store = state["modules"].get("CO2_Store", {}).get("properties", {})
        if "currentCapacity" in co2_store and "currentLevel" in co2_store:
            self._co2_store_headroom = max(0.0, co2_store["currentCapacity"] - co2_store["currentLevel"])
        else:
            self._co2_store_headroom = float("inf")  # tests con estado minimo, sin CO2_Store

        self._update_storm(sim_id)

        if self.storm_active:
            # BioSim (ResourceMover.performMalfunctions -> .malfunction())
            # zeroes maxFlowRates/desiredFlowRates/actualFlowRates for every
            # connector on this module while the malfunction is active - and
            # keeps doing so every tick. Calling set_flow here would send
            # the server's own updateDefinition handler a maxFlowRates of 0
            # (whatever it currently reads back), which it re-stores as the
            # new "initial" max (see setXInputs on a StoreFlowRateControllable
            # definition) - permanently corrupting the value that reset()
            # restores to once the malfunction is cleared, breaking the
            # module even after the storm ends. So: do not touch it while
            # storm_active, just let it sit at 0 until BioSim clears it.
            self._update_temperature(active=False)
            self._wear_compressor(active=False)
            self.output_pressure = 0.0
            return 0.0

        if self.auto_filter_cleaning and self.needs_filter_cleaning():
            self.clean_filter()
        if self.auto_maintenance and self.needs_maintenance():
            self.service_compressor()

        power = self.max_power if self.emergency_mode else self._demand_power(buffer_level)
        active = power > 0

        self._update_temperature(active)
        self._wear_compressor(active)
        self._degrade_filter(active)

        if self.emergency_mode:
            # emergency bypasses filter clogging and compressor wear/heat
            # derating (push raw gas through as fast as possible)
            effective_efficiency = 1.0
        else:
            effective_efficiency = self.filter_efficiency * self.compressor_efficiency * self._temperature_derate()

        raw_intake = power * CO2_PER_WATT
        clean_output = raw_intake * effective_efficiency
        self.output_pressure = BASE_OUTPUT_PRESSURE * effective_efficiency if active else 0.0

        set_flow(sim_id, MODULE, "consumers/Power", power)
        set_flow(sim_id, MODULE, "consumers/CO2", raw_intake)
        set_flow(sim_id, MODULE, "producers/CO2", clean_output)
        return power

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the CO2 actually compressed this tick (capado
        por el hueco real de CO2_Store - ver el comentario en apply())."""
        actual_intake = read_actual_flow(state, MODULE, "consumers", "CO2")
        actual_output = min(read_actual_flow(state, MODULE, "producers", "CO2"), self._co2_store_headroom)

        impurities_this_tick = actual_intake * (1 - self.filter_efficiency)
        clean_after_filter = actual_intake - impurities_this_tick
        lost_this_tick = max(0.0, clean_after_filter - actual_output)

        self.total_co2_compressed += actual_output
        self.total_impurities_filtered += impurities_this_tick
        self.total_co2_lost += lost_this_tick
        return actual_output

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "co2_comp": self.total_co2_compressed,
            "co2_lost": self.total_co2_lost,
            "impur": self.total_impurities_filtered,
            "filt_eff": self.filter_efficiency,
            "cmp_eff": self.compressor_efficiency,
            "temp": self.temperature,
            "press": self.output_pressure,
            "storm": self.storm_active,
            "emerg": self.emergency_mode,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
