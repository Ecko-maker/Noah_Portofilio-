# AI Monthly Briefing — Microsoft Foundry and Copilot Studio
**December 2026 · Reviewed 11 December 2026**

## Executive takeaway

Microsoft’s agent landscape is consolidating: **Microsoft Foundry** is the Azure platform for enterprise AI agents, models, tools and governance, while **Copilot Studio** is the low-code authoring surface for business agents, workflows and apps. The practical distinction is **control and surface**: Foundry serves platform engineering and production application development; Copilot Studio accelerates business automation. They are complementary rather than substitutes.

## 1. Microsoft Foundry: one enterprise AI platform

Formerly branded **Azure AI Studio / Azure AI Foundry**, Microsoft Foundry now consolidates models, agents, tools and knowledge under one management grouping and a single Azure resource-provider namespace. This is an architectural change, not just a rebrand: unified RBAC, networking and policies replace fragmented service-level administration, while Azure OpenAI users can upgrade a resource while preserving endpoints, API keys and state.

### What teams can build
- **Prompt agents:** declarative instructions plus a model and optional tools, hosted by Foundry with no application code or containers.
- **Hosted agents:** containerized custom code or frameworks such as Microsoft Agent Framework, LangChain/LangGraph or Semantic Kernel, run with managed endpoints, scaling, identity and observability.
- **Voice-based prompt agents:** managed real-time spoken experiences without owning voice orchestration infrastructure.
- **Model access:** Microsoft documents more than 10,000 models from Microsoft, OpenAI, Anthropic, Meta and other providers.
- **Tools and knowledge:** Foundry Toolbox adds tools; retrieval and memory support remains in preview according to the current overview.

### Enterprise posture
Foundry provides tracing, evaluation and monitoring dashboards (observability dashboards are documented as preview), together with Microsoft Entra identity, RBAC, content filters, network isolation and Azure Policy. Teams should still run their own security reviews: features and preview status should be checked before each deployment.

### Choosing a developer surface
| Surface | Best use |
| --- | --- |
| Foundry portal | Explore models, prototype prompts and build prompt agents without code |
| SDKs | Production applications in Python, C#, JavaScript or Java |
| Azure Developer CLI | Scaffold and deploy hosted agent projects |
| VS Code extension | Build and debug in the editor |
| Coding agents / MCP | Drive Foundry from development automation |

A sensible progression is **prompt agent → add tools/knowledge → hosted custom agent** as control, integration and compliance requirements grow.

## 2. Copilot Studio: low-code business solutions

Copilot Studio is a graphical studio for AI-powered **agents, workflows and apps**. Apps are in preview. It connects agents and automations to organizational data through prebuilt or custom connectors and publishes to Teams, Microsoft Copilot, websites, mobile apps and other channels.

- **Agents** reason over instructions and context, use tools and can be given their own account for proactive work.
- **Workflows** provide drag-and-drop automation with AI steps, testing and human-in-the-loop controls.
- **Agent flows** provide Power Automate-like native flows that can run standalone or act as agent tools, including prompts, agent calls and human review.
- **Harness choice matters:** the Microsoft Copilot harness supports agentic reasoning; the standard harness matches requests to designed topics; the Customer Conversation harness uses primary and specialized sub-agents with predictable topic handling and human escalation. Microsoft Copilot and Customer Conversation harnesses are documented as preview.

Copilot Studio also includes analytics, evaluations, test sets and shared graders, plus organizational inventory and administration. These capabilities support release hygiene but do not remove the need for explicit business-owner approval and monitored pilots.

## 3. Decision guide for this month

| Business question | Recommended starting point |
| --- | --- |
| Business users need a guided customer or employee assistant fast | Copilot Studio; match the harness to topic structure and escalation needs |
| Repeatable multi-system process with human checkpoints | Copilot Studio workflows or agent flows |
| Product team needs custom orchestration, code-level control and Azure governance | Foundry SDK / hosted agents |
| Lightweight agent or model experiment | Foundry portal prompt agent |
| Organizing a portfolio of agents, models and tools | Foundry control plane, then evaluate authoring tool by team skill |

## 4. Monthly action plan

1. **Inventory:** list existing Azure OpenAI, classic Foundry and Copilot Studio solutions, owners, data sources and channels.
2. **Select two pilots:** one citizen-developer workflow and one Foundry-hosted agent with real production governance needs.
3. **Gate by evidence:** define task success, escalation quality, latency, cost and safety checks before deployment; use evaluations in both platforms.
4. **Prepare migration:** review the classic-to-new Foundry guidance for APIs, SDKs, projects and resource administration before changing integrations.
5. **Review monthly:** track adoption, issues, human escalations, preview dependencies and estimated spend; promote only solutions that pass governance review.

## Source notes

- [Microsoft Foundry overview](https://learn.microsoft.com/en-us/azure/foundry/what-is-foundry) — branding, capabilities, architecture and migration details; Microsoft Learn page last updated **24 September 2026**.
- [Copilot Studio overview](https://learn.microsoft.com/en-us/microsoft-copilot-studio/fundamentals-what-is-copilot-studio) — agents, workflows, harnesses, operations and preview status; page last updated **27 October 2026**.
- [Copilot Studio documentation hub](https://learn.microsoft.com/microsoft-copilot-studio/) — training, implementation and troubleshooting resources.

This briefing summarizes Microsoft documentation and is not a substitute for pricing, licensing, security or legal review.
