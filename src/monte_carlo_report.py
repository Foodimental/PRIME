# src/monte_carlo_report.py
"""Informe HTML del Monte Carlo baseline-vs-ISRU (ver monte_carlo.py):
metricas de exito de mision comparadas entre los dos escenarios (tablas +
graficas) y desglose de que fallos se sortearon en cada trial y cual fue su
impacto. Mismo estilo visual que html_report.py (reutiliza sus constantes
de color y helpers), pero es un informe AGREGADO sobre N trials - no una
serie temporal de una sola mision, por eso no reusa line_chart (pensado
para eje X = tick) ni module_table."""
import statistics
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from .html_report import (
    SURFACE, PAGE, INK_PRIMARY, INK_SECONDARY, INK_MUTED, GRIDLINE,
    BASELINE as COLOR_BASELINE, BRAND_PRIMARY, BRAND_ACCENT,
    _style_axes, _fig_to_base64, dict_table, _metric_table,
)

FAULT_LABELS = {
    "dust_storm": "Tormenta de polvo (compresor)",
    "co2_capturer_fault": "Fallo captador CO2",
    "life_support_vccr_fault": "Fallo VCCR soporte vital",
    "incinerator_shutdown": "Apagon incinerador",
    "store_leak": "Fuga de store",
    "store_capacity_loss": "Perdida de capacidad de store",
    "earth_supply_cutoff": "Corte suministro Tierra",
    "culture_contamination": "Contaminacion de cultivo",
    "nozzle_jam": "Atasco de boquilla",
    "under_sterilization": "Esterilizacion insuficiente",
}

_LEGEND_KW = dict(loc="best", fontsize=8, labelcolor=INK_SECONDARY,
                   facecolor=SURFACE, edgecolor=GRIDLINE, framealpha=0.92)


def _fault_label(fault_type):
    return FAULT_LABELS.get(fault_type, fault_type)


def _mean(values):
    return statistics.mean(values) if values else 0.0


def _survival_rate(results, scenario):
    n = len(results)
    if n == 0:
        return 0.0
    hits = sum(1 for r in results if r[f"{scenario}_crew_alive"] == r["crew_total"])
    return 100 * hits / n


def _success_summary_table(results):
    rows = []
    for label, key in [
        ("Comida final (kg)", "food_final"),
        ("Reserva Tierra protegida (%, score comparable)", "reserva_protegida_pct"),
        ("Cobertura local de produccion (ratio_total, %)", "ratio_total"),
        ("Comida producida (total)", "produced_total"),
    ]:
        baseline_vals = [r[f"baseline_{key}"] for r in results]
        isru_vals = [r[f"isru_{key}"] for r in results]
        rows.append((
            label,
            f"{_mean(baseline_vals):.1f}", f"{_mean(isru_vals):.1f}",
            f"{min(baseline_vals):.1f}", f"{min(isru_vals):.1f}",
            f"{max(baseline_vals):.1f}", f"{max(isru_vals):.1f}",
        ))
    rows.append((
        "Tripulacion superviviente (%)",
        f"{_survival_rate(results, 'baseline'):.1f}", f"{_survival_rate(results, 'isru'):.1f}",
        "-", "-", "-", "-",
    ))
    return _metric_table(
        ["Metrica", "Media (baseline)", "Media (ISRU)",
         "Min (baseline)", "Min (ISRU)", "Max (baseline)", "Max (ISRU)"],
        rows,
    )


def _food_comparison_chart(results):
    fig, ax = plt.subplots(figsize=(8, 4), facecolor=PAGE)
    _style_axes(ax)
    trial_ids = [r["trial_id"] for r in results]
    width = 0.35
    ax.bar([i - width / 2 for i in trial_ids], [r["baseline_food_final"] for r in results],
           width, label="baseline", color=COLOR_BASELINE)
    ax.bar([i + width / 2 for i in trial_ids], [r["isru_food_final"] for r in results],
           width, label="ISRU", color=BRAND_PRIMARY)
    ax.set_xlabel("trial", fontsize=8)
    ax.set_ylabel("comida final (kg)", fontsize=8)
    ax.set_title("Comida final por trial", fontsize=10, fontweight="bold", loc="left")
    legend = ax.legend(**_LEGEND_KW)
    legend.get_frame().set_linewidth(0.8)
    return _fig_to_base64(fig)


def _ratio_chart(results):
    fig, ax = plt.subplots(figsize=(8, 4), facecolor=PAGE)
    _style_axes(ax)
    trial_ids = [r["trial_id"] for r in results]
    ax.bar(trial_ids, [r["isru_ratio_total"] for r in results], color=BRAND_PRIMARY, label="ISRU")
    ax.axhline(0.0, color=COLOR_BASELINE, linewidth=1.5, linestyle="--", label="baseline (siempre 0%)")
    ax.set_xlabel("trial", fontsize=8)
    ax.set_ylabel("autosuficiencia acumulada (%)", fontsize=8)
    ax.set_title("Autosuficiencia por trial (ISRU vs baseline)", fontsize=10, fontweight="bold", loc="left")
    legend = ax.legend(**_LEGEND_KW)
    legend.get_frame().set_linewidth(0.8)
    return _fig_to_base64(fig)


def _survival_chart(results):
    fig, ax = plt.subplots(figsize=(4.2, 4), facecolor=PAGE)
    _style_axes(ax)
    rates = [_survival_rate(results, "baseline"), _survival_rate(results, "isru")]
    ax.bar(["baseline", "ISRU"], rates, color=[COLOR_BASELINE, BRAND_PRIMARY])
    ax.set_ylabel("% trials con tripulacion 100% viva", fontsize=8)
    ax.set_ylim(0, 105)
    ax.set_title("Supervivencia de la tripulacion", fontsize=10, fontweight="bold", loc="left")
    return _fig_to_base64(fig)


def _fault_frequency_chart(results):
    counts = Counter()
    for r in results:
        for entry in r["schedule"]:
            counts[entry["type"]] += 1
    types = sorted(counts, key=lambda t: counts[t])
    fig, ax = plt.subplots(figsize=(7, 4), facecolor=PAGE)
    _style_axes(ax)
    ax.barh([_fault_label(t) for t in types], [counts[t] for t in types], color=BRAND_PRIMARY)
    ax.set_xlabel("veces sorteado", fontsize=8)
    ax.set_title("Frecuencia de cada tipo de fallo", fontsize=10, fontweight="bold", loc="left")
    return _fig_to_base64(fig)


def _fault_frequency_table(results):
    n = len(results)
    counts = Counter()
    for r in results:
        for entry in r["schedule"]:
            counts[entry["type"]] += 1
    rows = []
    for fault_type, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        rows.append((_fault_label(fault_type), str(count), f"{100 * count / n:.1f}%"))
    return _metric_table(["Fallo", "Veces sorteado", "% de trials"], rows)


def _fmt_dias(ticks_value):
    return f"{ticks_value / 24:.1f} d" if ticks_value is not None else "n/a"


def _wellbeing_table(results):
    """Metricas comparables entre baseline e ISRU (a diferencia de
    bienestar.riesgo, que lee campos de la impresora que en baseline nunca
    se actualizan y siempre da 100% de riesgo constante - ver
    BienestarTripulacion): nivel minimo de comida alcanzado, reserva de
    emergencia en dias (buffer_ticks: cuanto aguantaria la reserva Tierra
    si la produccion se parase hoy) y el cruce de autosuficiencia
    (ticks_to_self_sufficiency: cuando la produccion acumulada alcanzaria
    al consumo acumulado, al ritmo reciente). Ninguna depende de la
    impresora en si, solo de stores/consumo que existen igual en los dos
    escenarios."""
    baseline_min = [r["baseline_min_food"] for r in results]
    isru_min = [r["isru_min_food"] for r in results]

    baseline_buf = [r["baseline_buffer_ticks"] for r in results]
    isru_buf = [r["isru_buffer_ticks"] for r in results]
    baseline_buf_known = [v for v in baseline_buf if v is not None]
    isru_buf_known = [v for v in isru_buf if v is not None]

    baseline_ttss = [r["baseline_ticks_to_self_sufficiency"] for r in results]
    isru_ttss = [r["isru_ticks_to_self_sufficiency"] for r in results]
    baseline_reached = sum(1 for v in baseline_ttss if v == 0)
    isru_reached = sum(1 for v in isru_ttss if v == 0)
    baseline_pending = [v for v in baseline_ttss if v is not None and v > 0]
    isru_pending = [v for v in isru_ttss if v is not None and v > 0]

    n = len(results)
    rows = [
        ("Nivel minimo de comida alcanzado (kg)",
         f"{_mean(baseline_min):.1f}", f"{_mean(isru_min):.1f}",
         f"{min(baseline_min):.1f}", f"{min(isru_min):.1f}"),
        ("Reserva de emergencia si la produccion parase hoy",
         _fmt_dias(_mean(baseline_buf_known)) if baseline_buf_known else "n/a",
         _fmt_dias(_mean(isru_buf_known)) if isru_buf_known else "n/a",
         _fmt_dias(min(baseline_buf_known)) if baseline_buf_known else "n/a",
         _fmt_dias(min(isru_buf_known)) if isru_buf_known else "n/a"),
        ("Trials que ya alcanzaron autosuficiencia (cruce)",
         f"{baseline_reached}/{n}", f"{isru_reached}/{n}", "-", "-"),
        ("Cruce pendiente, ritmo reciente (dias mas)",
         _fmt_dias(_mean(baseline_pending)) if baseline_pending else "n/a (ninguno pendiente convergente)",
         _fmt_dias(_mean(isru_pending)) if isru_pending else "n/a (ninguno pendiente convergente)",
         "-", "-"),
    ]
    return _metric_table(
        ["Metrica", "Media (baseline)", "Media (ISRU)", "Peor caso (baseline)", "Peor caso (ISRU)"],
        rows,
    )


def _death_causes_table(results):
    """Desglose de causas REALES de muerte (leidas del log SLF4J de BioSim,
    ver monte_carlo._parse_death_causes - no una inferencia a partir del
    estado en el momento de morir)."""
    counts = {"baseline": Counter(), "isru": Counter()}
    for r in results:
        for scenario in ("baseline", "isru"):
            for event in r[f"{scenario}_death_events"]:
                counts[scenario][event.get("cause", "desconocida")] += 1
    all_causes = sorted(set(counts["baseline"]) | set(counts["isru"]))
    if not all_causes:
        return "<p><em>Ninguna muerte registrada en este batch.</em></p>"
    rows = [(cause, str(counts["baseline"][cause]), str(counts["isru"][cause])) for cause in all_causes]
    return _metric_table(["Causa", "Muertes baseline", "Muertes ISRU"], rows)


def _death_detail_rows(results):
    detail = []
    for r in results:
        for scenario, label in (("baseline", "baseline"), ("isru", "ISRU")):
            for event in r[f"{scenario}_death_events"]:
                detail.append({
                    "trial": r["trial_id"],
                    "escenario": label,
                    "tripulante": event["name"],
                    "tick": event["tick"],
                    "causa": event.get("cause", "desconocida"),
                })
    return detail


def _mean_trajectory(results, scenario, key):
    """Serie temporal media de `key` (food/water/power/food_impr_total/
    crew_alive) agregando la serie muestreada (~60 puntos, ver
    monte_carlo.run_scenario) de cada trial. Un trial con extincion total de
    la tripulacion corta su serie antes de tiempo (ver el early-break de
    run_scenario) - en vez de descartarlo de la media a partir de ahi (lo
    que haria desaparecer justo a los trials mas graves de la cola de la
    grafica), se usa forward-fill: el ultimo valor conocido de ese trial se
    mantiene para las muestras posteriores a su fin."""
    all_ticks = sorted({s["tick"] for r in results for s in r[f"{scenario}_series"]})
    trajectory = []
    for tick in all_ticks:
        values = []
        for r in results:
            candidates = [s for s in r[f"{scenario}_series"] if s["tick"] <= tick]
            if candidates:
                values.append(candidates[-1][key])
        if values:
            trajectory.append((tick, _mean(values)))
    return trajectory


def _trajectory_chart(results, key, ylabel, title):
    fig, ax = plt.subplots(figsize=(8, 4), facecolor=PAGE)
    _style_axes(ax)
    baseline_traj = _mean_trajectory(results, "baseline", key)
    isru_traj = _mean_trajectory(results, "isru", key)
    ax.plot([t for t, _ in baseline_traj], [v for _, v in baseline_traj],
            color=COLOR_BASELINE, linewidth=2, label="baseline")
    ax.plot([t for t, _ in isru_traj], [v for _, v in isru_traj],
            color=BRAND_PRIMARY, linewidth=2, label="ISRU")
    ax.set_xlabel("tick", fontsize=8)
    ax.set_ylabel(ylabel, fontsize=8)
    ax.set_title(title, fontsize=10, fontweight="bold", loc="left")
    legend = ax.legend(**_LEGEND_KW)
    legend.get_frame().set_linewidth(0.8)
    return _fig_to_base64(fig)


def _fault_impact_table(results):
    """Para cada tipo de fallo: autosuficiencia media de ISRU en los trials
    QUE lo sortearon vs los que NO lo sortearon - para ver cuales pesan mas
    sobre la produccion de comida del ISRU."""
    all_types = sorted({entry["type"] for r in results for entry in r["schedule"]})
    rows = []
    for fault_type in all_types:
        with_fault = [r["isru_ratio_total"] for r in results
                       if any(e["type"] == fault_type for e in r["schedule"])]
        without_fault = [r["isru_ratio_total"] for r in results
                          if not any(e["type"] == fault_type for e in r["schedule"])]
        rows.append((
            _fault_label(fault_type),
            f"{_mean(with_fault):.1f}%" if with_fault else "-",
            f"{_mean(without_fault):.1f}%" if without_fault else "-",
            str(len(with_fault)),
        ))
    return _metric_table(
        ["Fallo", "Autosuf. ISRU media CON este fallo", "Autosuf. ISRU media SIN el", "N trials con el fallo"],
        rows,
    )


def _trial_detail_rows(results):
    detail = []
    for r in results:
        detail.append({
            "trial": r["trial_id"],
            "n_fallos": r["n_faults"],
            "fallos": ", ".join(_fault_label(e["type"]) for e in r["schedule"]),
            "baseline_viva": f"{r['baseline_crew_alive']}/{r['crew_total']}",
            "baseline_comida": r["baseline_food_final"],
            "baseline_autosuf": r["baseline_ratio_total"],
            "isru_viva": f"{r['isru_crew_alive']}/{r['crew_total']}",
            "isru_comida": r["isru_food_final"],
            "isru_autosuf": r["isru_ratio_total"],
        })
    return detail


def _fault_schedule_rows(results):
    """Una fila por CADA fallo disparado en CADA trial (tick/duracion/
    intensidad/objetivo) - el desglose fino, no solo el conteo agregado."""
    detail = []
    for r in results:
        for entry in r["schedule"]:
            intensity = entry.get("intensity")
            detail.append({
                "trial": r["trial_id"],
                "fallo": _fault_label(entry["type"]),
                "tick": entry["tick"],
                "duracion": entry.get("duration", "-"),
                "intensidad": intensity.replace("_MALF", "") if intensity else "-",
                "objetivo": entry.get("store") or entry.get("target") or "-",
            })
    return detail


def render_report(meta, results):
    if not results:
        body = "<p><em>Sin trials.</em></p>"
    else:
        n = len(results)
        isru_food_wins = sum(1 for r in results if r["isru_food_final"] > r["baseline_food_final"])

        summary_table = _success_summary_table(results)
        wellbeing_table = _wellbeing_table(results)
        food_chart = _food_comparison_chart(results)
        ratio_chart = _ratio_chart(results)
        survival_chart = _survival_chart(results)
        fault_freq_chart = _fault_frequency_chart(results)
        fault_freq_table = _fault_frequency_table(results)
        fault_impact_table = _fault_impact_table(results)

        death_causes_table = _death_causes_table(results)
        death_detail = _death_detail_rows(results)
        death_table = dict_table(
            ["Trial", "Escenario", "Tripulante", "Tick", "Causa"],
            death_detail,
            keys=["trial", "escenario", "tripulante", "tick", "causa"],
        ) if death_detail else "<p><em>Ninguna muerte registrada en este batch.</em></p>"

        food_traj_chart = _trajectory_chart(results, "food", "Food_Store (kg)", "Comida en store (media, baseline vs ISRU)")
        water_traj_chart = _trajectory_chart(results, "water", "Potable_Water_Store", "Agua potable en store (media)")
        power_traj_chart = _trajectory_chart(results, "power", "General_Power_Store", "Energia en store (media)")
        production_traj_chart = _trajectory_chart(
            results, "food_impr_total", "comida impresa acumulada (kg)", "Produccion acumulada por impresora (media)")
        crew_traj_chart = _trajectory_chart(results, "crew_alive", "tripulantes vivos", "Tripulacion viva a lo largo de la mision (media)")

        trial_detail = _trial_detail_rows(results)
        trial_table = dict_table(
            ["Trial", "N fallos", "Fallos", "Tripulacion (baseline)", "Comida (baseline)", "Autosuf. (baseline)",
             "Tripulacion (ISRU)", "Comida (ISRU)", "Autosuf. (ISRU)"],
            trial_detail,
            keys=["trial", "n_fallos", "fallos", "baseline_viva", "baseline_comida", "baseline_autosuf",
                  "isru_viva", "isru_comida", "isru_autosuf"],
        )

        schedule_detail = _fault_schedule_rows(results)
        schedule_table = dict_table(
            ["Trial", "Fallo", "Tick", "Duracion", "Intensidad", "Objetivo"],
            schedule_detail,
            keys=["trial", "fallo", "tick", "duracion", "intensidad", "objetivo"],
        )

        body = f'''
  <div class="summary">
    <div class="stat"><span class="label">Trials</span><span class="value">{n}</span></div>
    <div class="stat"><span class="label">Ticks/trial</span><span class="value">{meta.get("ticks", "?")}</span></div>
    <div class="stat"><span class="label">ISRU gana en comida final</span>
      <span class="value">{isru_food_wins}/{n} ({100 * isru_food_wins / n:.0f}%)</span></div>
    <div class="stat"><span class="label">Supervivencia baseline</span>
      <span class="value">{_survival_rate(results, "baseline"):.0f}%</span></div>
    <div class="stat"><span class="label">Supervivencia ISRU</span>
      <span class="value">{_survival_rate(results, "isru"):.0f}%</span></div>
  </div>

  <h2>Metricas de exito de mision</h2>
  <p class="subtitle">"Cobertura local de produccion" es 0% en baseline por construccion (la impresora nunca corre
    alli) - no es un fallo a corregir, es el hecho que motiva la comparacion. "Reserva Tierra protegida" es el score
    pensado para comparar: que fraccion del stock inicial + todo lo reabastecido desde la Tierra sigue intacta al
    final - decae con el consumo normal en los dos escenarios, y mas rapido si earth_supply_cutoff corta el
    reabastecimiento, pero en ISRU la comida impresa cubre el consumo primero y protege esa reserva.</p>
  <div class="tables-grid"><div>{summary_table}</div></div>
  <div class="chart-grid">
    <figure class="chart"><img src="data:image/png;base64,{food_chart}" alt="Comida final por trial"></figure>
    <figure class="chart"><img src="data:image/png;base64,{ratio_chart}" alt="Autosuficiencia por trial"></figure>
    <figure class="chart"><img src="data:image/png;base64,{survival_chart}" alt="Supervivencia"></figure>
  </div>

  <h2>Bienestar / seguridad de la tripulacion (comparable)</h2>
  <p class="subtitle">bienestar.riesgo no entra aqui: depende de la impresora, que en baseline nunca corre y da un
    100% de riesgo constante por diseno - estas tres si son identicas en su definicion en los dos escenarios.</p>
  <div class="tables-grid"><div>{wellbeing_table}</div></div>

  <h2>Causas de muerte</h2>
  <p class="subtitle">Causa real, leida del log de BioSim (no inferida) - ver monte_carlo._parse_death_causes.</p>
  <div class="tables-grid"><div>{death_causes_table}</div></div>
  {death_table}

  <h2>Desglose de fallos</h2>
  <div class="chart-grid">
    <figure class="chart"><img src="data:image/png;base64,{fault_freq_chart}" alt="Frecuencia de fallos"></figure>
  </div>
  <div class="tables-grid">
    <div><h3>Frecuencia</h3>{fault_freq_table}</div>
    <div><h3>Impacto en autosuficiencia (ISRU)</h3>{fault_impact_table}</div>
  </div>

  <h2>Stores y produccion a lo largo de la mision (media de todos los trials)</h2>
  <div class="chart-grid">
    <figure class="chart"><img src="data:image/png;base64,{food_traj_chart}" alt="Comida en store"></figure>
    <figure class="chart"><img src="data:image/png;base64,{production_traj_chart}" alt="Produccion acumulada"></figure>
    <figure class="chart"><img src="data:image/png;base64,{water_traj_chart}" alt="Agua potable en store"></figure>
    <figure class="chart"><img src="data:image/png;base64,{power_traj_chart}" alt="Energia en store"></figure>
    <figure class="chart"><img src="data:image/png;base64,{crew_traj_chart}" alt="Tripulacion viva"></figure>
  </div>

  <h2>Detalle por trial</h2>
  {trial_table}

  <h2>Fallos disparados (uno por fila)</h2>
  {schedule_table}
'''

    html = f'''<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Monte Carlo: baseline vs ISRU - Mars to Table</title>
<style>
  body {{
    background: {PAGE}; color: {INK_PRIMARY};
    font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
    margin: 0; padding: 2rem;
  }}
  h1 {{
    font-size: 1.6rem; margin-bottom: 0.25rem; color: {BRAND_PRIMARY};
    display: inline-block; padding-bottom: 0.15rem; border-bottom: 4px solid {BRAND_ACCENT};
  }}
  h2 {{ font-size: 1.15rem; margin-top: 2.5rem; color: {BRAND_PRIMARY}; border-bottom: 2px solid {BRAND_PRIMARY}; padding-bottom: 0.4rem; }}
  h3 {{ font-size: 1rem; color: {BRAND_PRIMARY}; margin-bottom: 0.3rem; }}
  .subtitle {{ color: {INK_SECONDARY}; margin-top: 0.6rem; }}
  .summary {{
    background: {SURFACE}; border: 1px solid {GRIDLINE}; border-top: 4px solid {BRAND_ACCENT}; border-radius: 8px;
    padding: 1rem 1.5rem; margin: 1.5rem 0; display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0.75rem;
  }}
  .summary .stat {{ display: flex; flex-direction: column; }}
  .summary .stat .label {{ font-size: 0.75rem; color: {INK_MUTED}; }}
  .summary .stat .value {{ font-size: 1.3rem; font-weight: 700; color: {BRAND_PRIMARY}; }}
  .tables-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 1rem; align-items: start; }}
  .chart-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 0.5rem; margin: 1rem 0; }}
  figure.chart {{ margin: 0; background: {SURFACE}; border: 1px solid {GRIDLINE}; border-radius: 8px; padding: 0.5rem; }}
  figure.chart img {{ width: 100%; height: auto; display: block; }}
  .table-wrap {{ overflow-x: auto; background: {SURFACE}; border: 1px solid {GRIDLINE}; border-radius: 8px; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.85rem; white-space: nowrap; }}
  th, td {{ text-align: right; padding: 0.35rem 0.7rem; border-bottom: 1px solid {GRIDLINE}; }}
  th:first-child, td:first-child {{ text-align: left; }}
  th {{ color: {BRAND_PRIMARY}; font-weight: 700; background: rgba(255, 216, 128, 0.35); position: sticky; top: 0; }}
  tbody tr:hover {{ background: rgba(255, 216, 128, 0.18); }}
  footer {{ color: {INK_MUTED}; font-size: 0.8rem; margin-top: 3rem; }}
</style>
</head>
<body>
  <h1>Mars to Table &mdash; Monte Carlo: baseline vs ISRU</h1>
  <p class="subtitle">Comparacion pareada bajo fallos aleatorios &mdash; {meta.get("trials", "?")} trials, seed base {meta.get("seed", "?")}</p>
  {body}
  <footer>Generado por monte_carlo.py &mdash; sin conexion a internet.</footer>
</body>
</html>'''
    return html


def write_report(path, meta, results):
    html = render_report(meta, results)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        f.write(html)
