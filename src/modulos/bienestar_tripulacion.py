# src/modulos/bienestar_tripulacion.py
from ..biosim_client import read_metrics
from ..reporting import format_repr

# Modulo puramente derivado (sin conectores BioSim, no llama set_flow):
# reune bajo un nombre propio metricas que ya existen en otro sitio
# (fidelidad/diversidad/aceptabilidad de la dieta, calculadas en
# Impresora3D) y anade un indice de "riesgo" nuevo - un modelo Python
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
# dieta impresa (aceptabilidad_crew de Impresora3D, ya conectada a
# literatura real sobre monotonia alimentaria en misiones largas).

RESERVA_WEIGHT = 0.6   # peso del deficit de autosuficiencia en el riesgo
DIETA_WEIGHT = 0.4     # peso de la monotonia/mala fidelidad de la dieta impresa


class BienestarTripulacion:
    """Agrega fidelidad/diversidad/aceptabilidad de la dieta (ya calculadas
    en Impresora3D, aqui solo se leen) y deriva un indice de riesgo 0-100%
    combinando cuanto cubre la produccion local el consumo real de la
    tripulacion con la monotonia de la dieta impresa - un modelo propio y
    transparente, no una medida que BioSim calcule."""

    NAME = "bienestar_tripulacion"

    def __init__(self, impresora):
        self.impresora = impresora
        self.ratio_autosuficiencia = 0.0
        self.riesgo = 0.0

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
        food_consumido_total = metrics["food_actual"]
        food_producido_total = self.impresora.total_food_producido

        self.ratio_autosuficiencia = (
            food_producido_total / food_consumido_total if food_consumido_total else 0.0
        )
        reserva_risk = max(0.0, 1 - self.ratio_autosuficiencia)
        dieta_risk = 1 - self.impresora.aceptabilidad_crew()

        self.riesgo = 100 * (RESERVA_WEIGHT * reserva_risk + DIETA_WEIGHT * dieta_risk)
        return self.riesgo

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side. fidel_med/
        divers/acept reusan las mismas claves que Impresora3D (mismo
        concepto, ver COLUMN_LEGEND) - aqui solo se re-exponen agrupadas
        junto al riesgo derivado."""
        return {
            "fidel_med": self.impresora.fidelidad_acumulada,
            "divers": self.impresora.diversidad_menu(),
            "acept": self.impresora.aceptabilidad_crew(),
            "autosuf": self.ratio_autosuficiencia * 100,
            "riesgo": self.riesgo,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
