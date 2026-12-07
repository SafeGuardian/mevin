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
click press **Save**. The Android app works the same way.

## Local models

Any server with `/v1/chat/completions` and `/v1/models` works. Tool calls need a model and server that support them.
For a small context window, keep fewer skills and knowledge entries in the prompt: skills are loaded by a tool when
the agent needs them, not put into every prompt.

## GigaCode CLI as a model

See [gigacode.md](gigacode.md#mevin-uses-gigacodes-models).
