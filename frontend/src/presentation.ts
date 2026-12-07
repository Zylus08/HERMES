export const pretty = (value: unknown) => String(value ?? "Unknown").replaceAll("_", " ").replaceAll("-", " ").toLowerCase()
  .replace(/^\p{L}/u, (first) => first.toUpperCase());

export function clock(value: string | null | undefined) {
  if (!value) return "Pending";
  if (value.length === 10) {
    const day = new Date(value + "T00:00:00Z");
    return Number.isNaN(day.valueOf()) ? value : new Intl.DateTimeFormat(undefined, {
      day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
    }).format(day);
  }
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : new Intl.DateTimeFormat(undefined, {
    day: "numeric", month: "short", hour: "numeric", minute: "2-digit", timeZoneName: "short",
  }).format(date);
}

export function safeLink(value: string | null | undefined) {
  if (!value) return undefined;
  try {
    const link = new URL(value);
    return link.protocol === "https:" && !link.username && !link.password ? link.href : undefined;
  } catch { return undefined; }
}
