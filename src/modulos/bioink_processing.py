# src/modulos/bioink_processing.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer

MODULE = "BioinkProcessing_Centrifuge"

# Primera etapa del pipeline de bioink: concentra la Biomasa_F2 (micoproteina
# fibrosa de Fusarium) junto con el PHB de Cupriavidus (binder/viscosity) en
# la fraccion in-situ, recuperando agua gris en el centrifugado. La segunda
# etapa (mezclado con la fraccion terrestre + homogeneizado) es una clase
# aparte, ver src/modulos/bioink_blend.py - un Injector de BioSim solo
# puede tener UN biomassConsumer y UN biomassProducer (maxOccurs="1" en
# Framework.xsd) y Insitu_Bioink_Store necesita ser a la vez salida de esta
# etapa y entrada de la siguiente, asi que no cabia en un unico modulo (mismo
# patron que martian_CO2_capturer -> CO2_Compressed_Store ->
# FilterCompressor_Injector).
#
# Los "4 pasos internos" del diseño se reparten 2+2: _centrifuge/
# _heat_treat viven aqui (producen Insitu_Bioink_Store);
# _blend_earth/_homogenize viven en BioinkBlend (producen
# Final_Bioink_Store).

# MAX_BIOMASS_THROUGHPUT y PROCESSING_PAUSE_THRESHOLD estaban calibrados sin
# tener en cuenta el ritmo real de produccion de Fusarium (F2): medido en una
# tirada larga con el resto de la cadena, Fusarium_Biomass_Store crece de
# forma sostenida a solo ~0.33 kg/tick. Con el THROUGHPUT original (20/tick,
# ~60x mas rapido) el centrifugado vaciaba de un golpe cualquier acumulacion
# que superase el umbral de pausa (5kg) y volvia a quedarse pausado - mismo
# patron "todo o nada" que FreezeDried_Food_Injector con maxFlowRates=50
# (ver XML). Resultado observado: processing_paused=True practicamente todo
# el tiempo, Insitu_Bioink_Store siempre en 0 - el cuello de botella real
# de toda la cadena F1->F2->bioink->printer. Bajados a un ritmo que case
# con la produccion real de F2, con margen para procesar cuando haya algo de
# reserva sin volver a vaciarla de un tick.
MAX_BIOMASS_THROUGHPUT = 1.0     # kg Biomasa_F2 procesados / tick a maxima capacidad
PHB_RATIO_TARGET = 0.35          # kg PHB mezclado / kg Biomasa_F2 en la receta ideal (binder)
PROCESS_WATER_PER_KG = 0.05      # L agua gris consumida / kg Biomasa_F2 procesado (suspension/lavado)
RECOVERY_WATER_FRACTION = 1.3    # L agua gris recuperada / kg Biomasa_F2 procesado (deshidratacion neta positiva)
POWER_PER_KG_CENTRIFUGE = 5.0    # W / kg procesado (centrifugado + tratamiento termico)
MASS_LOSS_THERMAL = 0.05         # fraccion de masa concentrada perdida en el tratamiento termico (humedad)
INSITU_YIELD = 1 - MASS_LOSS_THERMAL

PROCESSING_PAUSE_THRESHOLD = 0.5  # kg; si Biomasa_F2_Store cae por debajo, se pausa el centrifugado

VISCOSITY_TARGET_PHB_RATIO = PHB_RATIO_TARGET  # viscosity=1 cuando el PHB incorporado alcanza la receta objetivo
VISCOSITY_SMOOTHING = 0.2                       # suavizado exponencial, mismo estilo que _update_climate en los fermentadores


class BioinkProcessing:
    """Controla BioinkProcessing_Centrifuge: concentra Biomasa_F2 + PHB en
    la fraccion in-situ (Insitu_Bioink_Store), recuperando agua gris.
    Pausa el procesado si Biomasa_F2_Store esta por debajo de un umbral, y
    deriva `viscosity` del ratio PHB/(PHB+proteina) realmente incorporado
    cada tick - BioinkBlend (etapa siguiente) lee esta propiedad para
    calcular su propia metrica de calidad. Tambien admite un fallo de
    esterilizacion triggeable (ver trigger_under_sterilization) que limita
    viscosity por una ventana de ticks."""

    NAME = "bioink_processing"

    def __init__(self):
        self.viscosity = 1.0
        self.processing_paused = False

        self.total_water_recovered = 0.0
        self.total_insitu_produced = 0.0

        # Fallo de esterilizacion (ver trigger_under_sterilization): el
        # tratamiento termico existe para "inactivar microorganismos" (ver
        # _heat_treat) - un fallo aqui (calentador insuficiente,
        # tiempo de exposicion corto) deja el lote mal esterilizado, que se
        # modela como un TECHO temporal sobre viscosity en vez de tocar
        # INSITU_YIELD: viscosity es lo que de verdad leen aguas abajo
        # BioinkBlend.bioink_quality y el filtro de aptitud/fidelidad
        # de Printer3D - degradar solo la cantidad (INSITU_YIELD) no
        # moveria esa logica en absoluto.
        self.viscosity_fault_ceiling = None
        self._sterilization_fault = FaultTimer()

    def trigger_under_sterilization(self, duration, ceiling=0.30):
        """Fuerza un fallo de esterilizacion durante `duration` ticks: la
        viscosity queda topada a `ceiling` (por defecto 0.30, por debajo
        del viscosity_min mas alto del catalogo, 0.65 - ver
        INITIAL_CATALOG en printer_3d.py, asi que los platos que lo
        requieren dejan de ser aptos mientras dure). Se auto-restaura sola
        al expirar la ventana (ver apply()); no hace falta llamar a nada
        para terminarla."""
        self.viscosity_fault_ceiling = ceiling
        self._sterilization_fault.start(duration)

    def _centrifuge(self, f2_available, phb_available, water_available, power_available):
        """Concentra Biomasa_F2 (micoproteina) junto con PHB_Store (binder),
        recuperando agua gris en el proceso. Devuelve las cantidades reales
        consumidas/recuperadas y la masa concentrada resultante (aun sin
        tratar termicamente)."""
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
        """Inactiva microorganismos y evapora una fraccion de humedad de la
        Biomasa_F2 concentrada; devuelve la masa lista para
        Insitu_Bioink_Store.

        Recibe solo f2_actual, no concentrated_mass (f2_actual+phb_actual):
        Insitu_Bioink_Store es Biomass y su biomassProducer solo empareja
        con el biomassConsumer real del modulo (consumers/Biomass ->
        Fusarium_Biomass_Store, mismo tipo) - ResourceMover empuja
        exactamente lo que ese consumer recogio (f2_actual), nunca la suma
        con el PHB recogido via consumers/Food (verificado, mismo limite que
        forzo separar BioinkProcessing_Blend en dos Injectors, ver ese
        modulo). El PHB consumido (phb_actual) sigue siendo real - reduce
        PHB_Store y alimenta el calculo de viscosity de mas abajo - pero su
        masa no contribuye a Insitu_Bioink_Store; se pierde como el resto
        del binder durante el centrifugado."""
        return f2_actual * INSITU_YIELD

    def apply(self, sim_id, state):
        """Decide el flujo de esta etapa a partir del estado actual, lo
        envia a BioSim y actualiza viscosity. Call BEFORE advance_tick."""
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
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve la bioink in-situ producida."""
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
