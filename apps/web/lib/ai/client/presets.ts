// What the AI panel (K-692) and the account page (K-693) need to draw their pickers: the presets and
// their labels, the providers and their suggested models. Browser-safe: no adapter or database code.
export {
  AI_AUDIENCES,
  AI_FORMATS,
  AI_LANGUAGES,
  AI_LENGTHS,
  AI_TASKS,
  AUDIENCES,
  FORMATS,
  LANGUAGES,
  LENGTHS,
  needsCompare,
  ON_DEVICE_TEXT_CAP,
  parsePreset,
  PRESET_VERSION,
  TASKS,
  type Preset,
  type PromptInput,
} from "../presets";
export { DEFAULT_MODELS, isKeyProvider, isModelId, KEY_PROVIDERS, MODELS } from "../providers/models";
export type { KeyProvider } from "../providers/types";
