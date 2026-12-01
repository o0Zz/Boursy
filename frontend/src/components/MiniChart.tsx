import { useEffect, useRef } from "react";
import { AreaSeries, ColorType, createChart, type UTCTimestamp } from "lightweight-charts";

const UP = "#34d399";
const DOWN = "#fb7185";

/** Small area chart of closes; green when the range ends up, red when it ends down. */
export default function MiniChart({
  points,
  up,
  intraday,
  height = 180,
}: {
  points: { time: number; value: number }[];
  up: boolean;
  intraday: boolean;
  height?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!ref.current) return;
    const chart = createChart(ref.current, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: "transparent" }, textColor: "#64748b", attributionLogo: false, fontSize: 10 },
      grid: { vertLines: { visible: false }, horzLines: { color: "rgba(30,41,59,0.6)" } },
      rightPriceScale: { borderVisible: false },
      timeScale: { borderVisible: false, timeVisible: intraday, secondsVisible: false },
      crosshair: { mode: 0 },
      handleScroll: false,
      handleScale: false,
    });
    const color = up ? UP : DOWN;
    chart
      .addSeries(AreaSeries, { lineColor: color, topColor: `${color}44`, bottomColor: `${color}00`, lineWidth: 2, priceLineVisible: false })
      .setData(points.map((p) => ({ time: p.time as UTCTimestamp, value: p.value })));
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [points, up, intraday]);

  return <div ref={ref} style={{ height }} className="w-full" />;
}
