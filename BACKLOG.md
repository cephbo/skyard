# Backlog

Ideas and requests that are agreed in principle but not built yet. Newest at the bottom.

## Another coding agent besides pi

skyard only runs pi (its flags, its session files for costs and titles, its settings). Making
the agent pluggable (e.g. Claude Code, opencode) means a small adapter per agent: the command
line for headless/interactive/review, where its session files are, and how to read costs and
the first message from them. Only worth it if that stays this simple.

## Costs as OpenRouter charges them (finding, 2026-11-30)

skyard's per-run costs are what pi writes into its session files (`usage.cost.total`). They
come out higher than OpenRouter's dashboard, most likely because pi prices cached input tokens
at the full input price; coding runs reuse a lot of cached context. The key's own numbers
(`skyard doctor`, `skyard costs`: "... used today") come straight from OpenRouter and are right.

Possible fixes, all provider-specific, so parked to keep skyard provider-agnostic:
- ask OpenRouter's `/api/v1/generation?id=<generation id>` for each call's `total_cost` (cache
  discount included) when a run ends: exact, but one request per model call, and pi would have
  to store the generation IDs;
- price each call from pi's token counts (input, cached, output) with OpenRouter's current
  prices from `/api/v1/models`, cache price included.
Until then, the per-run numbers are pi's estimate and the key line is the bill.
