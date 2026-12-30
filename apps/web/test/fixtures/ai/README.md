# AI provider fixtures (K-700)

Recorded-shape streams for the bring-your-own-model adapters (`lib/ai/providers`). Each `*-stream.sse`
is one full streamed answer in the provider's documented server-sent events format, ending with its
token usage; each `*-error-*.json` is the error body that provider documents for that status. No test
calls a real provider (AGENTS.md rule 14). The answer text in every stream is the same, so one
expectation covers all four: "The bill sets a $2,500 fee." with token counts that differ by provider.

- `anthropic-*`: Messages API, `stream: true` (message_start, content_block_delta, message_delta, message_stop).
- `openai-*`: Chat Completions with `stream_options.include_usage` (the last chunk has empty choices and the usage).
- `gemini-*`: `streamGenerateContent?alt=sse` (each event a whole GenerateContentResponse; the last has usageMetadata).
- `openrouter-*`: OpenRouter's OpenAI-compatible stream, with its `: OPENROUTER PROCESSING` comment lines.
