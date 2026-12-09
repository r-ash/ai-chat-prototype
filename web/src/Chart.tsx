import { format } from "d3-format";
import { useEffect, useRef, useState } from "react";
import embed, { type VisualizationSpec } from "vega-embed";
import type { ChartEvent } from "./chatAdapter";
import { usePrefersDark } from "./theme";

// Chart theme: the reference data-viz palette, with dark mode as its own selected steps.
// Categorical hues are assigned in this fixed order, never cycled.
const THEMES = {
  light: {
    categories: ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"],
    bar: "#2a78d6",
    text: "#0b0b0b",
    muted: "#52514e",
    grid: "#e6e5e0",
    rule: "#52514e",
  },
  dark: {
    categories: ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#0ca30c", "#9085e9", "#e66767"],
    bar: "#3987e5",
    text: "#f0efec",
    muted: "#c3c2b7",
    grid: "#3a3936",
    rule: "#c3c2b7",
  },
};

function vegaConfig(dark: boolean) {
  const t = dark ? THEMES.dark : THEMES.light;
  const font = "system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
  return {
    background: "transparent",
    font,
    range: { category: t.categories },
    mark: { color: t.bar },
    bar: { color: t.bar },
    line: { color: t.bar },
    rule: { color: t.rule },
    title: { color: t.text, subtitleColor: t.muted, fontSize: 15, fontWeight: 600, subtitleFontSize: 12, subtitlePadding: 4, offset: 12 },
    axis: { labelColor: t.muted, titleColor: t.muted, gridColor: t.grid, domainColor: t.grid, tickColor: t.grid, labelFontSize: 11, titleFontWeight: 500 },
    axisBand: { grid: false },
    point: { color: t.bar, opacity: 1 },
    legend: { labelColor: t.text, titleColor: t.muted, orient: "top", direction: "horizontal" },
    header: { labelColor: t.text, titleColor: t.muted },
    view: { stroke: null },
  };
}

export function Chart({ chart }: { chart: ChartEvent }) {
  const dark = usePrefersDark();
  const ref = useRef<HTMLDivElement>(null);
  const [showTable, setShowTable] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ref.current || showTable) return;
    // The title is drawn in HTML above the chart, where long source captions wrap on small
    // screens. Inside Vega, "container" sizing subtracts an unwrapped title from the plot.
    const { title: _title, ...plot } = chart.spec;
    const spec = { ...plot, config: vegaConfig(dark) } as VisualizationSpec;
    const result = embed(ref.current, spec, {
      renderer: "svg",
      actions: { export: true, source: false, compiled: false, editor: false },
    });
    result.catch((e: unknown) => setError(String(e)));
    return () => {
      result.then((r) => r.finalize()).catch(() => undefined);
    };
  }, [chart, dark, showTable]);

  return (
    <figure className="chart">
      <ChartTitle chart={chart} />
      {error ? <p className="chart-error">This chart could not be drawn: {error}</p> : null}
      {showTable ? <ChartTable chart={chart} /> : <div ref={ref} className="chart-canvas" />}
      <figcaption>
        <button type="button" className="link-button" onClick={() => setShowTable((v) => !v)}>
          {showTable ? "Show chart" : "Show as table"}
        </button>
      </figcaption>
    </figure>
  );
}

function ChartTable({ chart }: { chart: ChartEvent }) {
  const rows = ((chart.spec.data as { values?: Record<string, unknown>[] })?.values ?? []) as Record<string, unknown>[];
  return (
    <div className="chart-table">
      <table>
        <thead>
          <tr>
            {chart.columns.map((c) => (
              <th key={c.field} className={c.format ? "num" : undefined}>
                {c.title}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {chart.columns.map((c) => {
                const value = row[c.field];
                const text = c.format && typeof value === "number" ? format(c.format)(value) : String(value ?? "–");
                return (
                  <td key={c.field} className={c.format ? "num" : undefined}>
                    {text}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ChartTitle({ chart }: { chart: ChartEvent }) {
  const title = chart.spec.title as { text?: string; subtitle?: string[] } | undefined;
  return (
    <header className="chart-header">
      <p className="chart-title">{title?.text ?? chart.title}</p>
      {title?.subtitle?.map((line) => (
        <p key={line} className="chart-subtitle">
          {line}
        </p>
      ))}
    </header>
  );
}
