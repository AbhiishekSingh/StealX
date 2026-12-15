// Item master specification templates and weights — mirrors app/item_spec.py on the server.
// The browser uses this only to show tonnes as people type; the server recomputes and decides.

export type SpecField = {
  key: string; label: string; type: "number" | "choice" | "text"; unit?: string | null; options?: string[] | null;
  min?: number | null; max?: number | null; required: "always" | "pcs" | "optional";
};
export type Weight = { method: "per_m" | "plate" | "coil" | "none"; kg_per_m?: number; mill_length_m?: number; thickness_mm?: number };
export type ItemSpec = { spec: SpecField[]; grades: string[]; weight: Weight };

const DENSITY = 7.85;
const pos = (v: unknown) => Number(v) > 0;

export const METHOD_TEXT: Record<Weight["method"], string> = {
  per_m: "Per metre (bars, sections, pipes)", plate: "Plate / sheet (thickness × width × length)", coil: "Coil (pieces × coil weight)", none: "No conversion (MT or kg only)",
};

/** Tonnes for a quantity, or null with the reason when the weight can't be worked out ("weight pending"). */
export function toMt(item: ItemSpec | undefined, qty: number, unit: string, values: Record<string, unknown>): [number | null, string | null] {
  if (!(qty > 0)) return [null, null];
  if (unit === "MT") return [round(qty), null];
  if (unit === "KG") return [round(qty / 1000), null];
  const w = item?.weight ?? { method: "none" };
  if (w.method === "per_m") {
    const len = values.length_m || w.mill_length_m;
    return pos(len) && pos(w.kg_per_m) ? [round((qty * Number(len) * Number(w.kg_per_m)) / 1000), null] : [null, "Enter the length to work out the weight."];
  }
  if (w.method === "plate") {
    const { width_mm: wd, length_mm: ln } = values;
    return pos(w.thickness_mm) && pos(wd) && pos(ln)
      ? [round(qty * (Number(w.thickness_mm) / 1000) * (Number(wd) / 1000) * (Number(ln) / 1000) * DENSITY), null]
      : [null, "Enter width and length to work out the weight."];
  }
  if (w.method === "coil") return pos(values.coil_mt) ? [round(qty * Number(values.coil_mt)), null] : [null, "Enter the coil weight to work out the tonnes."];
  return [null, "This item has no weight rule yet. Order in MT or kg."];
}

export function missing(item: ItemSpec | undefined, values: Record<string, unknown>, unit: string): string[] {
  return (item?.spec ?? []).filter((f) => (f.required === "always" || (f.required === "pcs" && unit === "PCS")) && (values[f.key] ?? "") === "").map((f) => f.label);
}

export function canPieces(item: ItemSpec | undefined) {
  return !!item && item.weight?.method !== "none";
}

const round = (v: number) => Math.round(v * 1000) / 1000;

export const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_|_$/g, "").slice(0, 40) || "field";
