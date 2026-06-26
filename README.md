# Codex Usage Explorer

This is a small local reporter for Codex and Claude history files. It reads the
usage records already saved by the tools, so it does not recalculate tokens from
conversation text.

Motovation:
VS Code Codex extension doesn't expose usage information, however it is stored locally where the sessions themself are stored. This script allows you to inspect that usage and estimate costs for it and Claude as well.

Resources


## Examples

Codex usage for one day:

```bash
python3 usage_explorer.py --source codex --period day --date 2026-06-26
```

Codex usage by month:

```bash
python3 usage_explorer.py --source codex --period month
```

Codex usage for one year:

```bash
python3 usage_explorer.py --source codex --period year --date 2026
```

Show the individual sessions inside a day:

```bash
python3 usage_explorer.py --source codex --date 2026-06-26 --details
```

Include Claude local history too:

```bash
python3 usage_explorer.py --source all --period month
```

Export as CSV:

```bash
python3 usage_explorer.py --source codex --period day --format csv
```

Estimate price for Codex usage:

```bash
python3 usage_explorer.py --source codex --period day --date 2026-06-26 --price --price-model gpt-5.5 --price-context auto
```

Use long-context pricing when that applies:

```bash
python3 usage_explorer.py --source codex --period day --date 2026-06-26 --price --price-model gpt-5.5 --price-context long
```

Estimate Claude usage:

```bash
python3 usage_explorer.py --source claude --period month --price
```

## What The Columns Mean

- `input`: input tokens recorded for each turn.
- `cached_input`: Codex cached input tokens, or Claude cache-read tokens.
- `cache_created`: Claude cache-creation tokens. Codex does not expose this in
  the local `token_count` event I found.
- `output`: output tokens recorded for each turn.
- `reasoning`: Codex reasoning output tokens. This is part of the recorded
  usage, not an extra number to add on top of `total`.
- `total`: the recorded total for Codex; for Claude, input plus cache creation
  plus cache reads plus output.
- `peak_context`: the highest Codex input/window snapshot in the group.
- `cost_usd`: an estimate based on the selected rate card.
- `unpriced_turns`: rows that could not be priced because no matching model rate
  was found.

For Codex, the script sums each turn's `last_token_usage`. It does not sum the
`total_token_usage` snapshots, because those are cumulative within a thread and
would double count usage.

## Price Estimates

Pricing is opt-in because local Codex history often stores the token counts
without storing the exact model name beside them. Use `--price-model` for Codex
when the model is missing from the history file.

The current built-in OpenAI rate card includes:

- `gpt-5.5`
- `gpt-5.4`
- `gpt-5.4-mini`
- `gpt-5.4-nano`
- `gpt-5.3-codex`

OpenAI options:

- `--price-mode standard`
- `--price-mode batch`
- `--price-mode flex`
- `--price-mode priority`
- `--price-context short`
- `--price-context long`
- `--price-context auto`
- `--short-context-limit 272000`

The current built-in Claude rate card includes the recent Claude Opus, Sonnet,
Haiku, Fable, and Mythos rows from Anthropic's pricing page.

These estimates are useful for exploration, but they are not a billing source of
truth. ChatGPT Business or Enterprise Codex usage may be metered as credits or
subscription usage rather than API-token billing.

`--price-context auto` prices each Codex turn as short context when that turn's
input tokens are below `272000`, and long context otherwise. That lets one
month or year contain a mix of short and long turns.

## Reasoning Effort And Cost

Reasoning effort is not modeled as a separate price multiplier in this tool.
The rate card prices input, cached input, and output tokens. Higher reasoning
effort can still cost more because it often leads to more output tokens,
including reasoning output tokens.

In other words:

```text
Higher effort -> often more output tokens -> often higher cost
```

but not:

```text
Higher effort -> separate effort surcharge
```

The `reasoning` column is useful because it shows how much of the output was
reasoning output. Do not add it on top of `total`; it is already represented in
the recorded usage.

## Cost Conscious Levers

The biggest cost levers are usually:

- Choose a cheaper model when the task allows it. Moving from `gpt-5.5` to
  `gpt-5.4` or `gpt-5.4-mini` usually matters more than changing reasoning
  effort.
- Keep threads smaller. Long multi-turn sessions can become expensive because
  each new turn may resend a large conversation, tool, and file context.
- Start a fresh thread after a task is done. This is often the easiest way to
  stop old context from being carried into unrelated work.
- Avoid dumping large logs, files, or search results into the main thread unless
  they are needed. Large tool outputs can inflate later input tokens.
- Use lower reasoning effort for routine work. It may reduce output tokens, but
  treat it as an indirect cost control.
- Watch `peak_context`. If it is high, future turns in that thread are more
  likely to be expensive, even if the next prompt is short.
- Watch `cached_input`. Cached input is cheaper, but it is not free.

For quick checks, compare models on the same time window:

```bash
python3 usage_explorer.py --source codex --period month --date 2026-06 --price --price-model gpt-5.5 --price-context auto
python3 usage_explorer.py --source codex --period month --date 2026-06 --price --price-model gpt-5.4 --price-context auto
python3 usage_explorer.py --source codex --period month --date 2026-06 --price --price-model gpt-5.4-mini --price-context auto
```

Those commands do not mean the original turns actually used those models; they
show what the same recorded token usage would cost under each model's rates.
