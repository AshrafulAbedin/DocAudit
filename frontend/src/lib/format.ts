/** Display formatting. Money arrives as exact strings ("1150.00") and is shown as given,
 *  with thousands separators added but never rounded or turned into a float. */

const dateTime = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;
const DMY_DATE = /^(\d{2})-(\d{2})-(\d{4})$/;

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value < 10 ? 1 : 0)} ${units[unit]}`;
}

/** "1 page", "3 pages". */
export function countOf(n: number, noun: string): string {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
}

export function formatDateTime(iso: string): string {
  return dateTime.format(new Date(iso));
}

/** "2026-11-01" (ISO calendar date) → "01-11-2026" (DD-MM-YYYY). */
export function formatDate(isoDate: string | null | undefined): string {
  if (!isoDate) return "—";
  const match = ISO_DATE.exec(isoDate.trim());
  return match ? `${match[3]}-${match[2]}-${match[1]}` : isoDate;
}

/** "2026-11-01" → "01-11-2026" for form inputs (empty string when absent). */
export function formatDateInput(isoDate: string | null | undefined): string {
  return isoDate ? formatDate(isoDate) : "";
}

/** "01-11-2026" (DD-MM-YYYY) or "2026-11-01" → ISO "2026-11-01", or null if invalid. */
export function parseDateInput(raw: string): string | null {
  const text = raw.trim();
  const dmy = DMY_DATE.exec(text);
  const iso = dmy ? null : ISO_DATE.exec(text);
  if (!dmy && !iso) return null;
  const year = Number(dmy ? dmy[3] : iso![1]);
  const month = Number(dmy ? dmy[2] : iso![2]);
  const day = Number(dmy ? dmy[1] : iso![3]);
  const check = new Date(Date.UTC(year, month - 1, day));
  if (
    check.getUTCFullYear() !== year ||
    check.getUTCMonth() !== month - 1 ||
    check.getUTCDate() !== day
  ) {
    return null;
  }
  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

/** "1234567.50" → "1,234,567.50" (string work only: exact for any size). */
export function formatMoney(amount: string | null | undefined, currency?: string | null): string {
  if (amount === null || amount === undefined) return "—";
  const negative = amount.startsWith("-");
  const [whole, fraction] = amount.replace(/^-/, "").split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const text = `${negative ? "-" : ""}${grouped}${fraction !== undefined ? `.${fraction}` : ""}`;
  return currency ? `${text} ${currency}` : text;
}
