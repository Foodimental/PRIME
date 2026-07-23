# src/modulos/crew_wellbeing.py
from ..biosim_client import read_metrics
from ..reporting import format_repr

# Modulo puramente derivado (sin conectores BioSim, no llama set_flow):
# reune bajo un nombre propio metricas que ya existen en otro sitio
# (fidelidad/diversidad/aceptabilidad de la dieta, calculadas en
# Printer3D) y anade un indice de "risk" nuevo - un modelo Python
# simple y documentado, NO algo que BioSim simule.
#
# Verificado esta sesion antes de escribir esto: CrewProductivitySensor y
# los campos caloriesConsumed/potableWaterConsumed de cada CrewPerson son
# formulas fijas ligadas al horario de actividad programado (dormir/mision/
# ejercicio...), completamente desconectadas de si Food_Store/
# Potable_Water_Store tienen algo real que ofrecer - confirmado corriendo
# un baseline (sin cadena ISRU) y el sistema completo con niveles de comida
# muy distintos y comparando esos campos: salieron identicos en ambos casos.
# Por eso `riesgo` no usa ninguna senal nativa de CrewPerson - se construye
# solo con dos senales que si responden de verdad a lo que hace nuestro
# sistema: cuanto cubre la produccion local el consumo real de la
# tripulacion (ratio de autosuficiencia), y que tan variada/fiel es la
# dieta impresa (crew_acceptability de Printer3D, ya conectada a
# literatura real sobre monotonia alimentaria en misiones largas).

RESERVE_WEIGHT = 0.6   # peso del deficit de autosuficiencia en el riesgo
DIET_WEIGHT = 0.4     # peso de la monotonia/mala fidelidad de la dieta impresa


class CrewWellbeing:
    """Agrega fidelidad/diversidad/aceptabilidad de la dieta (ya calculadas
    en Printer3D, aqui solo se leen) y deriva un indice de riesgo 0-100%
    combinando cuanto cubre la produccion local el consumo real de la
    tripulacion con la monotonia de la dieta impresa - un modelo propio y
    transparente, no una medida que BioSim calcule."""

    NAME = "crew_wellbeing"

    def __init__(self, printer):
        self.printer = printer
        self.self_sufficiency_ratio = 0.0
        self.risk = 0.0

    def apply(self, sim_id, state):
        """No hay conectores BioSim que fijar aqui - este modulo es
        derivado puro, pero mantiene la misma forma apply()/record_result()
        que el resto de modulos para encajar en el bucle de simulation.py
        sin casos especiales."""
        return 0.0

    def record_result(self, state):
        """Recalcula el indice de riesgo a partir del estado ya avanzado.
        Devuelve el riesgo actual (0-100%)."""
        metrics = read_metrics(state)
        # food_actual ya viene acumulado desde el inicio de la mision (ver
        # el comentario extenso en mission_row, reporting.py) - no hace
        # falta acumularlo aqui.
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
        divers/acept reusan las mismas claves que Printer3D (mismo
        concepto, ver COLUMN_LEGEND) - aqui solo se re-exponen agrupadas
        junto al riesgo derivado."""
        return {
            "fidel_med": self.printer.accumulated_fidelity,
            "divers": self.printer.menu_diversity(),
            "accept": self.printer.crew_acceptability(),
            "selfsuf": self.self_sufficiency_ratio * 100,
            "risk": self.risk,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
