---
name: claude-review-comments
description: On every PR, Claude review findings live only as inline comments in Files changed; fixed threads are resolved automatically
metadata:
  type: feedback
---

On **every** pull request, Claude's review findings appear **only as inline comments in "Files changed"**, never as a separate comment on the overview (Conversation) page. When a push fixes a finding, its thread is **resolved automatically**, so it collapses everywhere and only open findings stay expanded.

**Why:** the owner reads findings in Files changed and does not want them repeated, expanded, on the overview. GitHub always mirrors line comments on the overview and that cannot be turned off; resolving a thread is the only way to collapse it there.

**How to apply:**
- `claude-review.yml`: the review jobs post inline comments only; the `recheck` job replies "✅ Fixed" / "⏳ Still open"; the separate `resolve` job (needs `contents: write`, plain shell, no AI) resolves the Fixed threads.
- After every push that answers findings, check with `gh api graphql` that each "✅ Fixed" thread has `isResolved: true` before telling the owner it is done. If not, look at the `resolve` job's log and fix the cause; never leave it to the owner to resolve by hand.
- Never give the AI job `contents: write`; keep write access in the no-AI `resolve` job.
