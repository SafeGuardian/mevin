<div align="center">

# M E V I N

### Your models. Your machines. Your AI agent.

**Self-hosted AI agent runtime for software engineering, automation and everyday work.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
![Deployment](https://img.shields.io/badge/Deployment-Self--hosted-6366F1?style=flat-square)
![MCP](https://img.shields.io/badge/MCP-Compatible-0F172A?style=flat-square)
![Status](https://img.shields.io/badge/Status-Active%20development-D97706?style=flat-square)

[**Quick start**](#quick-start) · [**Capabilities**](#capabilities) · [**Architecture**](#architecture) · [**Models**](#models) · [**Documentation**](#documentation)

</div>

---

## Meet Mevin

Mevin brings local and cloud language models, development tools, computers, memory and automation into a single runtime. It can investigate a codebase, make changes, run checks, delegate work to sub-agents and operate connected machines — all from a web panel or a paired Android client.

Unlike a chat-only interface, Mevin maintains task state, orchestrates tools and can adapt its inference budget to the work at hand.

## Capabilities

| Component | What it brings |
| :--- | :--- |
| **Agent Core** | Multi-step execution, planning, recovery, persistent task state and result verification. |
| **Code Engine** | Symbol indexing, definitions, references, dependency analysis and multi-file patches. |
| **Test & Diagnostic Engine** | Build, lint and test detection, structured diagnostics, monorepo support and regression baselines. |
| **Workspace Engine** | Parallel sub-agents with separate Git worktrees and integration checks before accepting merges. |
| **Inference Controller** | Adaptive reasoning budgets, model escalation, fast models for service jobs, and prefill/decode telemetry. |
| **Connected Computers** | Execute commands on registered PCs and servers, synchronize workspaces and run project checks. |
| **Memory & Knowledge** | Persistent memory, knowledge base, skills, playbooks and on-demand context. |
| **Integrations** | MCP, Git/GitHub, browser automation, GigaCode CLI, Telegram, Slack and scheduled tasks. |
| **Clients** | Streaming web panel with visible reasoning, per-chat models and QR-based Android pairing. |

## Architecture

```mermaid
flowchart TD
    WEB["Web panel"] --> CORE
    PHONE["Android client"] --> CORE
    MCP["MCP clients"] --> CORE

    CORE["MEVIN · Agent Core<br/>Planning · Autonomy · Context · Verification"]
    CORE --> INF["Inference Controller"]
    CORE --> ENG["Engineering Engine"]
    CORE --> INT["Integrations & Automation"]

    INF --> LLM["Local / cloud models"]
    ENG --> CODE["Code · LSP · Patch · Tests"]
    ENG --> WT["Workspace Engine<br/>Parallel Git worktrees"]
    CODE --> VM["Debian execution environment"]
    WT --> VM
    CODE --> PC["Connected PCs / servers"]
    INT --> EXT["Browser · MCP · Bots · Scheduler"]

    classDef core fill:#4F46E5,stroke:#818CF8,color:#FFFFFF
    classDef engine fill:#0F766E,stroke:#5EEAD4,color:#FFFFFF
    class CORE core
    class INF,ENG,INT engine
```

### Engineering workflow

Mevin can inspect a repository using its symbol index and optional language servers, delegate independent changes to sub-agents, apply patches and execute project checks.

```mermaid
flowchart LR
    A["Plan"] --> B["Inspect"]
    B --> C["Implement"]
    C --> D["Build & test"]
    D --> E{"Verify"}
    E -->|Pass| F["Accept"]
    E -->|Fail| C
    E -->|Unverified| G["Needs verification"]
```

Worktree-based development separates sub-agent changes. Integration failures trigger rollback in the default checked merge workflow. Worktree separation and runtime restrictions are not a substitute for a hardened security sandbox.

### Adaptive inference

The optional **Inference Controller** adjusts reasoning effort and token budgets according to progress, errors and observed model performance. It can use a separate fast model for memory, compression and routing, and escalate difficult steps to a stronger model.

| Default policy | Value |
| :--- | :--- |
| Reasoning levels | 256 / 512 / 1024 / 2048 / 4096 tokens |
| Initial budget | 1024 tokens |
| Target reasoning time | 60 seconds |
| Stream reasoning cutoff | 90 seconds |
| Telemetry | TTFT, prefill, decode, cached tokens and reasoning usage |

These are configurable defaults, not performance guarantees. Actual enforcement and metrics depend on provider support and streaming behavior.

## Quick start

**Requirements:** Python 3.11+ and Git. The core server uses FastAPI, Uvicorn and HTTPX; heavier integrations are optional.

```bash
git clone https://github.com/SafeGuardian/mevin.git
cd mevin
sh install.sh
mevin serve
```

Open **http://127.0.0.1:8031**. On the first installation, the setup command initializes the data directory and prints the generated panel password.

| Installation | Command / guide |
| :--- | :--- |
| Recommended | `sh install.sh` |
| All optional integrations | `sh install.sh --extras=all` |
| Systemd service | `sh install.sh --service` |
| Docker Compose / pipx | [Installation guide](docs/install.md) |
| HTTPS / nginx | [Reverse proxy configuration](deploy/nginx-example.conf) |

To connect a model, open the panel settings and configure your provider, endpoint and model. See [model configuration](docs/models.md) for provider-specific options.

## Models

Use the model that fits your hardware, budget and task. Mevin is designed to work with multiple inference backends instead of locking the runtime to a single provider.

| Backend | Integration |
| :--- | :--- |
| Local inference | Strata, Ollama and OpenAI-compatible endpoints |
| Cloud inference | OpenAI-, Gemini- and Anthropic-compatible APIs |
| GigaCode CLI | Use GigaCode models in Mevin; expose Mevin to GigaCode via MCP |

Provider capabilities differ, particularly for reasoning budgets, tool calling, vision and telemetry. See [models](docs/models.md) and [GigaCode integration](docs/gigacode.md).

## Documentation

| Getting started | Engineering & operations |
| :--- | :--- |
| [Installation & deployment](docs/install.md) | [Agent tools & Code Engine](docs/tools.md) |
| [Configuration & environment](docs/configuration.md) | [Security & approvals](docs/security.md) |
| [Models & providers](docs/models.md) | [Bots & scheduling](docs/bots.md) |
| [Connect phones & computers](docs/connect.md) | [GigaCode CLI & MCP](docs/gigacode.md) |
| [Optional extras](docs/extras.md) | [Troubleshooting](docs/troubleshooting.md) |

## Command line

```text
mevin setup                       Initialize configuration
mevin serve                       Start the web panel and API
mevin doctor                      Inspect installed tools and extras
mevin token create --name NAME    Create a client token
mevin gigacode connect             Register Mevin with GigaCode CLI
mevin pc --server URL --token T --name N
                                  Connect a PC or server
```

## Security & deployment

Mevin supports workspace restrictions, a secrets vault, registered machine tokens and user approval for detected dangerous remote commands. Remote execution and project build scripts can run code with significant privileges: use trusted machines, least-privilege accounts and appropriate OS isolation.

For network access, configure HTTPS and authentication. For managed Linux deployments, the SSH deployment script supports staged installation, graceful task draining and systemd socket activation.

Read the [security guide](docs/security.md) before connecting production infrastructure.

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e '.[all,dev]'
python -m pytest
```

Some integration tests and tools require additional system dependencies or services. Mevin is under active development; experimental features should be evaluated on non-production projects first.

---

<div align="center">

**MEVIN** · Built by **SafeGuardian**

Self-hosted by design. Model-independent by architecture.

[Documentation](#documentation) · [Repository](https://github.com/SafeGuardian/mevin)

Mevin is proprietary software of SafeGuardian.

</div>
