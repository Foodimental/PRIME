# src/html_report.py
"""Reporte final de mision: un .html autocontenido (sin dependencias
externas ni conexion a internet) con la vision de mision y una seccion por
cada modulo activo con su propia serie temporal.

Mayormente TABLAS (como las que ya se ven en consola), mas graficas de
tendencia para los stores principales de mision (comida, autosuficiencia,
agua, potencia, residuos, aire) - las tablas dan valores exactos y se leen
mejor cuando hay muchas columnas por modulo; las graficas se reservan para
lo que de verdad se beneficia de ver una forma/tendencia de un vistazo. Un
glosario COMPACTO y plegable por seccion (no uno global) explica las
claves cortas tipo "co2_cap"/"filt_eff" justo donde se usan.

Este modulo no sabe nada de modulos concretos (co2_capturer, impresora_3d,
...) - solo consume listas de dicts {tick, **columns()} igual que
reporting.py consume columns() sin conocer el modulo, para no tener que
tocar este fichero cada vez que se anade un modulo nuevo."""
import base64
import io
from pathlib import Path

import matplotlib
matplotlib.use("Agg")  # sin display/X server - solo renderiza a PNG en memoria
import matplotlib.pyplot as plt

from .reporting import (
    autosuficiencia_stats, success_metrics, CUMULATIVE_COLUMNS, COLUMN_LEGEND, SELF_SUFFICIENCY_WINDOW,
)

# Nombres legibles para las secciones de modulo - los NAME de cada clase son
# identificadores snake_case (co2_capturer, bienestar_tripulacion...), no
# titulos pensados para un lector. Solo cubre los modulos que existen hoy;
# uno nuevo cae al fallback automatico (_pretty_name) sin romper nada.
MODULE_TITLES = {
    "co2_capturer": "Captador de CO2",
    "filter_compressor": "Compresor-Filtro",
    "cupriavidus_fermenter": "Fermentador F1 (Cupriavidus necator)",
    "fusarium_fermenter": "Fermentador F2 (Fusarium venenatum)",
    "procesado_biotinta": "Procesado de Biotinta",
    "mezcla_biotinta": "Mezcla de Biotinta",
    "impresora_3d": "Impresora 3D",
    "higiene_grey_water": "Higiene / Agua Gris",
    "bienestar_tripulacion": "Bienestar de la Tripulacion",
    "power_backup": "Backup de Energia (Solar)",
    "potable_water_backup": "Backup de Agua Potable",
}


def _pretty_name(name):
    return MODULE_TITLES.get(name, name.replace("_", " ").title())

# Marca del proyecto: morado + dorado. El dorado (#ffd880) es demasiado
# claro para leerse como linea fina sobre fondo claro (mismo problema que
# la skill de dataviz ya senala para su propio slot "yellow" - contraste
# sub-3:1), asi que en graficas se usa solo como acento de UI (fondos,
# hover, chips); para lineas de datos se usa un ambar mas oscuro de la
# misma familia (#c98500, el mismo paso "yellow" que la skill valida para
# modo oscuro, aqui reaprovechado por legibilidad en claro).
BRAND_PRIMARY = "#6b558e"   # morado - acento principal (titulos, valores destacados)
BRAND_ACCENT = "#ffd880"    # dorado - acento de UI (fondos, hover, chips)
BRAND_ACCENT_LINE = "#c98500"  # ambar oscuro - variante del dorado apta para lineas de datos

SURFACE = "#fcfcfb"
PAGE = "#f9f9f7"
INK_PRIMARY = "#0b0b0b"
INK_SECONDARY = "#52514e"
INK_MUTED = "#898781"
GRIDLINE = "#e1e0d9"
BASELINE = "#c3c2b7"
STATUS_GOOD = "#0ca30c"

MISSION_NUMERIC_KEYS = ["food", "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct"]
MISSION_GLOSSARY_KEYS = ["food", "food_liof", "food_impr", "food_consumido", "food_tierra", "food_prod",
                          "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct"]


def _style_axes(ax):
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(BASELINE)
    ax.grid(True, color=GRIDLINE, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(colors=INK_MUTED, labelsize=8)
    ax.title.set_color(INK_PRIMARY)
    ax.xaxis.label.set_color(INK_SECONDARY)
    ax.yaxis.label.set_color(INK_SECONDARY)


def _fig_to_base64(fig):
    buf = io.BytesIO()
    # dpi alto (~2x lo que pediria el tamano en pantalla) a proposito: la
    # imagen se muestra con width:100% en CSS, asi que en pantallas HiDPI/
    # Retina (2-3 px fisicos por px CSS) una imagen renderizada a 110dpi se
    # ve borrosa al ampliarla - sobre-renderizar y dejar que el navegador
    # reduzca es la tecnica estandar de "retina asset", nunca al reves.
    fig.savefig(buf, format="png", dpi=220, facecolor=fig.get_facecolor(), bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def line_chart(x, series, title, ylabel, figsize=(6.4, 3.2), hlines=None):
    """Grafica de lineas de una o varias series sobre el mismo eje (un solo
    eje siempre). `series`: dict ordenado {nombre: [valores]}. `hlines`:
    lista opcional de (valor, etiqueta, color) para lineas de referencia.

    Estilo matplotlib por defecto a proposito (fondo blanco, colores del
    ciclo estandar, sin nada de marca) - pedido explicitamente para que las
    graficas del reporte de mision se parezcan a las del proyecto anterior
    (tests/test_integration.py -> graficar_integration, ver
    plots/resultados_integration.png alli: un grid denso de paneles
    sencillos, no graficas "disenadas"). No usa _style_axes/CATEGORICAL
    (la paleta de marca) a proposito - monte_carlo_report.py sigue usando
    esas para sus propias graficas, sin tocar."""
    fig, ax = plt.subplots(figsize=figsize, facecolor="white")
    ax.grid(True, color="#e6e6e6", linewidth=0.7, zorder=0)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for name, values in series.items():
        ax.plot(x, values, linewidth=1.6, label=name, solid_capstyle="round")
    for value, label, color in (hlines or []):
        ax.axhline(value, color=color, linewidth=1.0, linestyle="--", label=label)
    if len(series) > 1 or hlines:
        ax.legend(loc="best", fontsize=8, frameon=False)
    ax.set_title(title, fontsize=10.5, fontweight="bold", pad=8)
    ax.set_ylabel(ylabel, fontsize=8.5)
    ax.set_xlabel("tick", fontsize=8.5)
    ax.tick_params(labelsize=8, colors="#444444")
    return _fig_to_base64(fig)


def _fmt(value):
    if isinstance(value, bool):
        return "si" if value else ""
    if isinstance(value, float):
        return f"{value:.2f}"
    return "" if value is None else str(value)


def dict_table(headers, rows_of_dicts, keys=None, header_titles=None):
    """Tabla HTML generica a partir de una lista de dicts - headers son las
    etiquetas de columna, keys (si se da) el orden/subset de claves a leer
    de cada dict (por defecto, las keys del primer dict). header_titles
    (opcional, mismo orden que headers): texto de tooltip nativo del
    navegador por columna - para las claves cortas tipo "co2_cap" que se
    entienden mejor con el glosario a mano (ver _legend_html) sin tener que
    ensanchar la tabla con nombres largos. Envuelta en un div con scroll
    horizontal propio porque algunos modulos tienen muchas columnas."""
    if not rows_of_dicts:
        return "<p><em>Sin datos.</em></p>"
    keys = keys or list(rows_of_dicts[0].keys())
    header_titles = header_titles or [None] * len(headers)
    thead = "".join(
        f'<th title="{t}">{h}</th>' if t else f"<th>{h}</th>"
        for h, t in zip(headers, header_titles)
    )
    body_rows = []
    for row in rows_of_dicts:
        cells = "".join(f"<td>{_fmt(row.get(k))}</td>" for k in keys)
        body_rows.append(f"<tr>{cells}</tr>")
    return (f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead>'
            f'<tbody>{"".join(body_rows)}</tbody></table></div>')


def _metric_table(headers, rows_of_tuples):
    """Tabla mas simple a partir de tuplas ya formateadas (metric, val1,
    val2, ...) - para los bloques tipo "Mission summary" donde cada fila es
    una metrica distinta, no una serie temporal."""
    thead = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows_of_tuples)
    return f'<div class="table-wrap"><table><thead><tr>{thead}</tr></thead><tbody>{body}</tbody></table></div>'


def _mission_summary_tables(rows):
    """Recrea el bloque de texto que antes se imprimia en consola
    (print_mission_summary) como tablas HTML - min/max/final, origen de la
    comida, reserva restante, autosuficiencia."""
    summary_rows = []
    for key in MISSION_NUMERIC_KEYS:
        values = [r[key] for r in rows]
        summary_rows.append((key, f"{min(values):.1f}", f"{max(values):.1f}", f"{values[-1]:.1f}"))
    summary_rows.append(("Ticks simulados", "", "", str(len(rows))))
    summary_rows.append(("Tripulacion al final", "", "", rows[-1]["crew"]))
    summary_html = _metric_table(["Metrica", "Min", "Max", "Final"], summary_rows)

    last = rows[-1]
    totals = {key: last[key] for key in CUMULATIVE_COLUMNS}
    combined = sum(totals.values())
    source_rows = [(key, f"{totals[key]:.1f}", f"{totals[key] / combined * 100 if combined else 0:.1f}%")
                    for key in CUMULATIVE_COLUMNS]
    source_html = _metric_table(["Origen", "Total", "%"], source_rows)

    reserve_html = _metric_table(["Reserva", "Restante"], [
        ("Tierra", f"{last['food_tierra']:.1f}"),
        ("Producido", f"{last['food_prod']:.1f}"),
    ])

    stats = autosuficiencia_stats(rows)
    if stats["ticks_to_self_sufficiency"] == 0:
        cruce = "ya alcanzada"
    elif stats["ticks_to_self_sufficiency"] is None:
        cruce = "no alcanzada al ritmo actual"
    else:
        cruce = f"tick {last['tick'] + stats['ticks_to_self_sufficiency']:.0f}"
    buffer_txt = "n/a" if stats["buffer_ticks"] is None else f"{stats['buffer_ticks'] / 24:.0f} dias"
    autosuf_html = _metric_table(["Autosuficiencia", "Valor"], [
        ("Ritmo producido (media mision completa)", f"{stats['produced_rate_total']:.2f} /tick"),
        ("Ritmo consumido (media mision completa)", f"{stats['consumed_rate_total']:.2f} /tick"),
        (f"Ritmo producido (ultimos {min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)} ticks)",
         f"{stats['produced_rate']:.2f} /tick"),
        (f"Ritmo consumido (ultimos {min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)} ticks)",
         f"{stats['consumed_rate']:.2f} /tick"),
        ("Ratio acumulado (mision completa)", f"{stats['ratio_total']:.1f}%"),
        (f"Ratio reciente (ultimos {min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)} ticks)",
         f"{stats['ratio_window']:.1f}%"),
        ("Cruce autosuficiencia", cruce),
        ("Reserva de emergencia", buffer_txt),
    ])

    return summary_html, source_html, reserve_html, autosuf_html


def _success_metrics_table(module_series, mission_rows):
    """Tabla de las 3 metricas de 'exito' de la cadena ISRU completa (ver
    reporting.success_metrics) - None (--baseline, esos modulos nunca
    tickean) se muestra como 'n/a' en vez de un 0 enganoso."""
    metrics = success_metrics(module_series, mission_rows)
    rows = []
    for label, key, unit in [
        ("Eficiencia conversion CO2 -> alimento", "co2_conversion_efficiency", "kg biotinta / mol CO2"),
        ("Autonomia energetica (CO2 marciano / energia)", "energia_marciana", "mol CO2 / Wh"),
        ("Ratio de cierre del ciclo CO2 (F1 <-> F2)", "ciclo_co2", "%"),
    ]:
        value = metrics[key]
        if value is None:
            valor_txt = "n/a"
        elif unit == "%":
            valor_txt = f"{value * 100:.1f}%"
        else:
            valor_txt = f"{value:.4f}"
        rows.append((label, valor_txt, "" if value is None else unit))
    return _metric_table(["Criterio de exito", "Valor", "Unidad"], rows)


def _mission_charts(rows, module_series=None):
    """Tendencias de mision: comida, autosuficiencia, y los stores
    principales de soporte vital (agua, potencia, residuos, aire) - el
    resto del detalle (min/max/final, origen, reserva...) va en tablas, ver
    _mission_summary_tables.

    Agua potable y Potencia anaden una segunda linea con el nivel del store
    de backup correspondiente (ver power_backup.py/potable_water_backup.py)
    cuando ese modulo esta presente en module_series - se lee de ahi (no de
    rows, que no lleva backup_lvl) y con el mismo tick de muestreo del
    modulo (--print-every, mas espaciado que rows) para que ambas lineas
    compartan un unico eje x consistente; main_lvl del propio modulo
    sustituye a water/power de rows por el mismo motivo. Sin ese modulo
    (p.ej. tests que pasan module_series={}), cae al comportamiento previo
    de una sola linea sobre rows."""
    ticks = [r["tick"] for r in rows]
    charts = []
    module_series = module_series or {}

    charts.append(("Comida disponible", line_chart(
        ticks, {
            "food": [r["food"] for r in rows],
            "food_tierra": [r["food_tierra"] for r in rows],
            "food_prod": [r["food_prod"] for r in rows],
        }, "Comida Disponible (total / reserva Tierra / producido)", "kg (Food_Store)")))

    ratios = [100 * r["food_impr"] / r["food_consumido"] if r["food_consumido"] else 0.0 for r in rows]
    charts.append(("Autosuficiencia", line_chart(
        ticks, {"autosuficiencia": ratios}, "Ratio de Autosuficiencia Acumulada", "%",
        hlines=[(100.0, "100% (autosuficiente)", STATUS_GOOD)])))

    water_backup = module_series.get("potable_water_backup")
    if water_backup:
        wticks = [r["tick"] for r in water_backup]
        charts.append(("Agua potable", line_chart(
            wticks, {
                "water": [r["main_lvl"] for r in water_backup],
                "backup": [r["backup_lvl"] for r in water_backup],
            }, "Agua Potable (principal / backup)", "L (Potable_Water_Store)")))
    else:
        charts.append(("Agua potable", line_chart(
            ticks, {"water": [r["water"] for r in rows]}, "Agua Potable", "L (Potable_Water_Store)")))

    power_backup = module_series.get("power_backup")
    if power_backup:
        pticks = [r["tick"] for r in power_backup]
        charts.append(("Potencia", line_chart(
            pticks, {
                "power": [r["main_lvl"] for r in power_backup],
                "backup": [r["backup_lvl"] for r in power_backup],
            }, "Potencia Disponible (principal / backup)", "W (General_Power_Store)")))
    else:
        charts.append(("Potencia", line_chart(
            ticks, {"power": [r["power"] for r in rows]}, "Potencia Disponible", "W (General_Power_Store)")))

    charts.append(("Residuos", line_chart(
        ticks, {"dry_waste": [r["dry_waste"] for r in rows], "dirty_water": [r["dirty_water"] for r in rows]},
        "Residuos Acumulados en Cabina", "kg / L")))

    charts.append(("Aire de cabina", line_chart(
        ticks, {"o2_pct": [r["o2_pct"] for r in rows], "co2_pct": [r["co2_pct"] for r in rows]},
        "O2 / CO2 en Cabina", "%")))

    crew_total = rows[0]["crew_total"]
    charts.append(("Tripulacion viva", line_chart(
        ticks, {"crew_alive": [r["crew_alive"] for r in rows]}, "Tripulacion Viva", "personas",
        hlines=[(crew_total, f"{crew_total} (dotacion inicial)", STATUS_GOOD)])))

    return charts


def _glossary_html(keys, open_by_default=False):
    """Glosario COMPACTO y plegable (native <details>, sin JS) de solo las
    claves relevantes a la seccion donde se inserta - reusa COLUMN_LEGEND de
    reporting.py, mismo glosario que ya se ve en consola (print_legend).
    Uno pequeno por seccion en vez de un glosario gigante al principio: mas
    facil de mirar sin perder el sitio en la seccion que se esta leyendo."""
    keys = [k for k in dict.fromkeys(keys) if k not in ("tick", "crew")]
    if not keys:
        return ""
    items = "".join(
        f"<li><code>{key}</code> &mdash; {COLUMN_LEGEND.get(key, '(sin descripcion)')}</li>"
        for key in keys
    )
    open_attr = " open" if open_by_default else ""
    return f'<details class="glossary"{open_attr}><summary>Glosario</summary><ul>{items}</ul></details>'


def _mapping_glossary_html(title, mapping):
    """Glosario generico key->descripcion, mismo estilo visual que
    _glossary_html pero para un dict arbitrario en vez de columns() +
    COLUMN_LEGEND - usado por extra_legends (ver render_report), p.ej. el
    decodificador nombre-corto -> nombre-completo de impresora_3d. Este
    modulo sigue sin saber nada de impresora_3d en concreto: solo renderiza
    el dict que le pasan, quien sea que lo haya generado."""
    if not mapping:
        return ""
    items = "".join(f"<li><code>{key}</code> &mdash; {value}</li>" for key, value in sorted(mapping.items()))
    return f'<details class="glossary"><summary>{title}</summary><ul>{items}</ul></details>'


def module_table(name, series):
    """Tabla HTML con la serie temporal completa de un modulo (tick +
    columns() muestreados cada --print-every ticks) - misma informacion que
    print_module_row en consola, pero todas las filas juntas en vez de solo
    la ultima."""
    if not series:
        return "", []
    keys = [k for k in series[0].keys() if k != "tick"]
    headers = ["tick"] + keys
    header_titles = [None] + [COLUMN_LEGEND.get(k) for k in keys]
    table_html = dict_table(headers, series, keys=["tick"] + keys, header_titles=header_titles)

    bool_stats = []
    for key in keys:
        sample = series[0][key]
        if isinstance(sample, bool):
            pct_active = 100 * sum(1 for row in series if row[key]) / len(series)
            bool_stats.append(f"{key}: activo el {pct_active:.1f}% de las filas muestreadas")
    return table_html, bool_stats


# Paleta viva (saturada, distinguible) para las graficas condensadas por
# modulo - a proposito distinta del ciclo por defecto de line_chart (mas
# apagado): aqui varias series comparten un mismo eje, asi que necesitan
# separarse a simple vista.
_VIVID_COLORS = ["#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4",
                  "#42d4f4", "#f032e6", "#9a6324", "#000075", "#a9a9a9",
                  "#469990", "#800000", "#808000"]

def _condensed_module_chart(ticks, chart_series, title, figsize=(5.6, 3.2)):
    """Todas las series de un modulo en un mismo eje, colores vivos +
    leyenda. Cambia a escala simetrica-logaritmica (symlog, no log puro:
    admite ceros sin romperse - casi toda columna acumulada empieza en 0)
    cuando los picos de las distintas series difieren mucho (>50x) - sin
    esto, una serie en kg y otra en 0-1 en el mismo eje lineal aplasta la
    mas pequena contra el fondo."""
    fig, ax = plt.subplots(figsize=figsize, facecolor="white")
    ax.grid(True, color="#e6e6e6", linewidth=0.6, zorder=0)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)

    for i, (key, values) in enumerate(chart_series.items()):
        color = _VIVID_COLORS[i % len(_VIVID_COLORS)]
        ax.plot(ticks, values, color=color, linewidth=1.5, label=key, solid_capstyle="round")

    peaks = [max((abs(v) for v in values), default=0) for values in chart_series.values()]
    significant_peaks = [p for p in peaks if p > 0]
    if len(significant_peaks) >= 2 and max(significant_peaks) / min(significant_peaks) > 50:
        ax.set_yscale("symlog", linthresh=max(1e-3, min(significant_peaks) / 2))

    # Leyenda SIEMPRE fuera del area de datos (debajo, en varias columnas) -
    # loc="best" se probo primero, pero con varias series + escala symlog
    # con frecuencia no encontraba un hueco libre y acababa tapando datos.
    n_cols = min(len(chart_series), 4)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.16), fontsize=7,
              frameon=False, ncol=n_cols)
    ax.set_title(title, fontsize=9, fontweight="bold", pad=6)
    ax.set_xlabel("tick", fontsize=7.5)
    ax.tick_params(labelsize=7, colors="#444444")
    return _fig_to_base64(fig)


def _module_charts(series):
    """Condensa TODAS las columnas NUMERICAS de un modulo en UNA sola
    grafica (no una por columna, ni partida en dos - ver
    _condensed_module_chart para como se mantienen legibles series de
    escalas muy distintas en el mismo eje) - agnostico al modulo concreto
    (mismo espiritu que module_table): no necesita saber que significa
    cada columna. Se saltan bools (ya resumidos como % en bool_stats, ver
    module_table) y valores no numericos (p.ej. "plato" en Impresora3D)."""
    if not series:
        return []
    ticks = [row["tick"] for row in series]
    keys = [k for k in series[0].keys() if k != "tick"]
    numeric_keys = [k for k in keys
                     if isinstance(series[0][k], (int, float)) and not isinstance(series[0][k], bool)]
    if not numeric_keys:
        return []

    chart_series = {key: [row[key] for row in series] for key in numeric_keys}
    img = _condensed_module_chart(ticks, chart_series, "Evolucion de parametros")
    return [("parametros", img)]


def render_report(meta, rows, module_series, extra_legends=None):
    """Ensambla el HTML completo. meta: dict con ticks/dias/baseline/etc
    para la cabecera. rows: serie de mision completa (un dict por tick).
    module_series: {module_name: [ {tick, **columns()}, ... ]}. extra_legends:
    {module_name: {key: descripcion}} opcional - glosario extra por modulo
    ademas del de columns() (p.ej. impresora_3d pasa su decodificador de
    nombres cortos de plato) - este fichero no sabe que significa cada uno,
    solo los renderiza si vienen."""
    extra_legends = extra_legends or {}
    last = rows[-1] if rows else {}

    if rows:
        summary_html, source_html, reserve_html, autosuf_html = _mission_summary_tables(rows)
        success_html = _success_metrics_table(module_series, rows)
        mission_charts = _mission_charts(rows, module_series)
    else:
        summary_html = source_html = reserve_html = autosuf_html = success_html = "<p><em>Sin datos.</em></p>"
        mission_charts = []

    charts_html = "".join(
        f'<figure class="chart"><img src="data:image/png;base64,{img}" alt="{title}"></figure>'
        for title, img in mission_charts
    )

    mission_glossary_html = _glossary_html(MISSION_GLOSSARY_KEYS) if rows else ""

    module_html = []
    for name, series in module_series.items():
        if not series:
            continue
        table_html, bool_stats = module_table(name, series)
        stats_html = "".join(f"<li>{line}</li>" for line in bool_stats)
        stats_block = f'<ul class="stats">{stats_html}</ul>' if stats_html else ""
        module_glossary_html = _glossary_html(series[0].keys())
        extra_glossary_html = _mapping_glossary_html("Nombres completos", extra_legends.get(name))
        module_charts_html = "".join(
            f'<figure class="chart chart-small"><img src="data:image/png;base64,{img}" alt="{key}"></figure>'
            for key, img in _module_charts(series)
        )
        module_html.append(f'''
          <section class="module">
            <h3>{_pretty_name(name)}</h3>
            {module_glossary_html}
            {extra_glossary_html}
            {stats_block}
            <div class="chart-grid">{module_charts_html}</div>
            {table_html}
          </section>''')

    html = f'''<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Reporte de mision - Mars to Table</title>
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
  figure.chart-small {{ max-width: 460px; }}
  figure.chart {{ margin: 0; background: {SURFACE}; border: 1px solid {GRIDLINE}; border-radius: 8px; padding: 0.5rem; }}
  figure.chart img {{ width: 100%; height: auto; display: block; }}
  section.module {{ margin-top: 1.5rem; padding-top: 0.5rem; border-top: 1px solid {GRIDLINE}; }}
  ul.stats {{ color: {INK_SECONDARY}; font-size: 0.9rem; }}
  details.glossary {{ margin: 0.4rem 0 0.8rem; font-size: 0.82rem; color: {INK_SECONDARY}; }}
  details.glossary summary {{
    cursor: pointer; display: inline-block; color: {BRAND_PRIMARY}; font-weight: 600;
    background: {BRAND_ACCENT}; border-radius: 999px; padding: 0.15rem 0.75rem;
  }}
  details.glossary ul {{ margin: 0.5rem 0 0; padding-left: 1.1rem; }}
  details.glossary code {{ color: {BRAND_PRIMARY}; }}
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
  <h1>Mars to Table &mdash; Reporte de Mision</h1>
  <p class="subtitle">{meta.get("ticks", "?")} ticks simulados ({meta.get("dias", "?")} dias terrestres)
     {" &mdash; MODO BASELINE (sin cadena ISRU)" if meta.get("baseline") else ""}</p>

  <div class="summary">
    <div class="stat"><span class="label">Tripulacion</span><span class="value">{last.get("crew", "-")}</span></div>
    <div class="stat"><span class="label">Comida (nivel final)</span><span class="value">{last.get("food", 0):.1f} kg</span></div>
    <div class="stat"><span class="label">Reserva Tierra restante</span><span class="value">{last.get("food_tierra", 0):.1f} kg</span></div>
    <div class="stat"><span class="label">Reserva producido restante</span><span class="value">{last.get("food_prod", 0):.1f} kg</span></div>
    <div class="stat"><span class="label">O2 en cabina</span><span class="value">{last.get("o2_pct", 0):.2f}%</span></div>
    <div class="stat"><span class="label">CO2 en cabina</span><span class="value">{last.get("co2_pct", 0):.2f}%</span></div>
  </div>

  <h2>Vision de Mision</h2>
  {mission_glossary_html}
  <div class="chart-grid">{charts_html}</div>
  <div class="tables-grid">
    <div><h3>Resumen (Min / Max / Final)</h3>{summary_html}</div>
    <div><h3>Origen de la Comida</h3>{source_html}</div>
    <div><h3>Reserva Restante por Origen</h3>{reserve_html}</div>
    <div><h3>Autosuficiencia</h3>{autosuf_html}</div>
    <div><h3>Criterios de Exito (cadena ISRU)</h3>{success_html}</div>
  </div>

  <h2>Modulos</h2>
  {"".join(module_html)}

  <footer>Generado por simulation.py &mdash; sin conexion a internet.</footer>
</body>
</html>'''
    return html


def write_report(path, meta, rows, module_series, extra_legends=None):
    html = render_report(meta, rows, module_series, extra_legends=extra_legends)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path
