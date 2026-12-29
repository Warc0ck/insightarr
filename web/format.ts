export let zone = "Europe/Helsinki";
export const time = (t: number|null|undefined, date = false) =>
  t
    ? new Date(t * 1000).toLocaleString("en-GB", {
        timeZone: zone,
        day: date ? "numeric" : undefined,
        month: date ? "short" : undefined,
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : "—";
export const dur = (n: number|null) =>
  n == null || n < 0
    ? "—"
    : n < 60
      ? Math.round(n * 10) / 10 + " s"
      : n < 3600
        ? Math.floor(n / 60) + "m " + Math.floor(n % 60) + "s"
        : (n / 3600).toFixed(1) + " h";
export const speed = (n: number|null) =>
  n == null
    ? "—"
    : n > 1048575
      ? (n / 1048576).toFixed(1) + " MiB/s"
      : Math.round(n / 1024) + " KiB/s";
export function gigabytes(bytes:number|null) {
  if(bytes==null) return "—";
  if(bytes>0 && bytes<10_000_000) return "<0.01 GB";
  return (bytes/1_000_000_000).toLocaleString("en-GB",{minimumFractionDigits:2,maximumFractionDigits:2})+" GB";
}

export function setZone(value:string) { zone=value }
