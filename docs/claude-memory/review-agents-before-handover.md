---
name: review-agents-before-handover
description: "Before giving commit/PR commands, run mle-reviewer (Fable) then code-reviewer (Sonnet) on the change, one agent at a time"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 9acbac14-04d8-46cc-a5c4-4d0acb28bc58
  modified: 2026-11-16T06:39:29.585Z
---

Before handing over commit and PR commands for a code change, run the `mle-reviewer` agent (Fable) on matcher/ML changes, then the `code-reviewer` agent (Sonnet), one at a time, never in parallel. Then call the Fable advisor before declaring done. User said yes on 2026-11-16.

**Why:** the user set a role table (Fable for planning and ML/security review, Sonnet for code review) and wants it used; their global rules allow only one agent at a time.

**How to apply:** fix real findings (with approval if they touch new files), report what each reviewer found in the Done message. Agents live in ~/.claude-antigravity/agents/ (CLAUDE_CONFIG_DIR). Related: [[ci-before-commit]], [[pr-description-format]].
