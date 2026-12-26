# Models

Open **Settings → Models**. The main connection is one base URL and key; more providers can be added below it.
Every chat can pick its own model from all providers. Reasoning from models that send it is shown above the answer.

| Type | Base URL | Key |
|---|---|---|
| OpenAI-compatible (Ollama, Strata, vLLM, LM Studio, OpenRouter, …) | e.g. `http://127.0.0.1:11434/v1` | if the server needs one |
| OpenAI | `https://api.openai.com/v1` | API key |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` (filled in) | key from Google AI Studio |
| Anthropic | `https://api.anthropic.com` | API key |
| GigaCode CLI | none: Mevin runs your `gigacode` | none: uses the CLI's login |

Gemini uses Google's OpenAI-compatible endpoint, so streaming and tool calls go the same way as for OpenAI.

**Deleting a provider** takes two clicks: **Delete** turns into **Really delete?** for 4 seconds. After the second
click press **Save**. At Maximum, sensitive provider configuration is managed in the web panel rather than synced to Android.

## Local models

Any server with `/v1/chat/completions` and `/v1/models` works. Tool calls need a model and server that support them.
For a small context window, keep fewer skills and knowledge entries in the prompt: skills are loaded by a tool when
the agent needs them, not put into every prompt.

## GigaCode CLI as a model

See [gigacode.md](gigacode.md#mevin-uses-gigacodes-models).

## Adaptive inference

Enable the optional Inference Controller under Settings. It can adjust reasoning budgets based on progress and errors, use a fast model for service jobs, and escalate difficult work. Default progressive levels are 256, 512, 1024, 2048 and 4096 tokens, starting at 1024, with a 60-second target and a 90-second streaming cutoff. These controls are provider-dependent.

The context budget is in characters, not tokens. For local models, begin conservatively and measure TTFT, prefill/decode speed and cache hits rather than maximizing context blindly. Keep external fallback and escalation models authorized for the same data as the main model. See [configuration](configuration.md).

For Strata Inkling, `prefixPin` is an opt-in client marker: when the chat model is manually marked `prefix` in `modelCaps`, agent steps send `strata_prefix: {"messages": 1}` so the stable system prefix can be pinned and reused across chats. Service calls (compression, memory and routing) do not pin their one-off prompts. The setting only affects servers that implement this Strata extension; use it with a local server trusted to cache the system prompt. Multi-slot reuse also requires the Strata server to run with `STRATA_INKLING_PIN_ROUTE=1`.
