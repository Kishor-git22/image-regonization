---
name: app-pr-visuals
description: "Every app PR needs real before/after screenshots and videos recorded from the actual app (Android emulator), 1920x1080, not simulations"
metadata:
  node_type: memory
  type: feedback
  originSessionId: 9acbac14-04d8-46cc-a5c4-4d0acb28bc58
  modified: 2026-11-19T04:28:08.536Z
---

From 19 Nov 2026, every PR that changes the phone app must carry real before and after screenshots and videos recorded from the actual app, at 1920 x 1080 (H.264, CRF <= 18, no captions). A rendering or simulation is not acceptable; the user rejected one ("i need exact before and after in the mobile app not just a random one").

**Why:** the user's PR template requires visual documentation for UI changes, and they want to see the real app behaviour.

**How to apply:** record with the Android emulator (its virtual camera can show a chosen artwork on the wall), "before" from origin/main via a temporary git worktree + Metro, "after" from the branch; `adb screenrecord`, then convert to 1920x1080. The user does not want to record on their phone. gh cannot upload media, so give the files and tell the user where to drag them in the PR. Related: [[pr-description-format]], [[review-agents-before-handover]].
