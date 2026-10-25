// Categorical slots stepped for HomeOrch's dark surface (#111827); validated for CVD separation and contrast.
export const SERIES = ['#3987e5', '#d95926', '#199e70', '#c98500'];

export function formatBytesRate(v: number): string {
  if (v >= 1e9) return `${(v / 1e9).toFixed(1)} GB/s`;
  if (v >= 1e6) return `${(v / 1e6).toFixed(1)} MB/s`;
  if (v >= 1e3) return `${(v / 1e3).toFixed(0)} kB/s`;
  return `${v.toFixed(0)} B/s`;
}
