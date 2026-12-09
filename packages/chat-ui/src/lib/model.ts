/**
 * A model's name as a person reads it, from what the gateway lists (`GET /v1/models`): each model's `name` from
 * models/manifest.json, the only place a model is named (suveryn-tracker#335). A name the list doesn't know (an
 * earlier answer's model since replaced) is shown as it is, without its file type and quantisation. Vendor logos are
 * not used (they are the vendors' trademarks), only the name as text.
 */
import type { ModelInfo } from "../api";

let known: ModelInfo[] = [];

/** The models the gateway listed, kept for the names here (the list is fetched once a session and when it changes). */
export function rememberModels(models: ModelInfo[]): ModelInfo[] {
  known = models;
  return models;
}

/** A model by its id or one of its files (an answer names the file llama-server served). */
export function modelFor(idOrFile: string | null | undefined, models: ModelInfo[] = known): ModelInfo | undefined {
  if (!idOrFile) return undefined;
  const key = idOrFile.split("/").pop()!.toLowerCase();
  return models.find((m) => m.id.toLowerCase() === key || (m.files ?? []).some((f) => f.toLowerCase() === key));
}

export function modelName(idOrFile: string | null | undefined, models: ModelInfo[] = known): { full: string; family: string } | null {
  if (!idOrFile) return null;
  const m = modelFor(idOrFile, models);
  const full = m?.name || idOrFile.split("/").pop()!.replace(/\.gguf$/i, "").replace(/(-\d{5}-of-\d{5})?$/i, "")
    .replace(/(-UD)?-(I?Q\d.*|F16|BF16)$/i, "");
  return { full, family: full.split(/[-\s]/)[0] };
}
