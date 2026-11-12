const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const date = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" });
const dateTime = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

/** Format an API decimal string for display. No arithmetic is done on it. */
export const formatMoney = (v: string | null | undefined) =>
  v == null || v === "" ? "—" : Number.isFinite(Number(v)) ? money.format(Number(v)) : v;
export const formatDate = (v: string | null | undefined) => (v ? date.format(new Date(v.length === 10 ? `${v}T00:00:00` : v)) : "—");
export const formatDateTime = (v: string | null | undefined) => (v ? dateTime.format(new Date(v)) : "—");
