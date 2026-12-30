// The on-device assistant loop's public surface (K-736, decision 0722). The drawer (K-737) imports
// this module from its lazy chunk, so no page pulls it into first-load JavaScript.
export {
  runOnDeviceTurn,
  stepLine,
  ON_DEVICE_MAX_STEPS,
  ON_DEVICE_RESULT_CHARS,
  TOO_LARGE,
  type LanguageModelApi,
  type LanguageModelSession,
  type OnDeviceDeps,
  type OnDeviceDownloadEvent,
  type OnDeviceEvent,
  type OnDeviceHistoryMessage,
  type OnDeviceResult,
  type OnDeviceStop,
  type OnDeviceTurnInput,
} from "./loop";
export {
  onDeviceProtocolText,
  onDeviceProtocolTexts,
  onDeviceResponseConstraint,
  onDeviceSystemPrompt,
  onDeviceToolLine,
  ON_DEVICE_PROTOCOL_VERSION,
  parseStep,
  type OnDeviceTool,
  type ParsedStep,
} from "./protocol";
