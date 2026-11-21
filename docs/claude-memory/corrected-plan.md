---
name: corrected-plan
description: "ArtLens direction — phone app first, ArtLens-1 parallel track; real-photo collection DROPPED 2026-11-13; gallery events added."
metadata:
  node_type: memory
  type: project
  originSessionId: 9acbac14-04d8-46cc-a5c4-4d0acb28bc58
  modified: 2026-11-11T10:43:09.557Z
---

On 2026-11-11 the user accepted a corrected plan (reviewed by a stronger model) after Phase 1c:

- **App first:** thin Expo app (camera → /v1/scan → result) before more matcher work, (no photo-collection mode).
- **2026-11-13 change:** the user dropped real-photo collection entirely (no labelled test set, issues #20–22 closed). Matcher decisions use the synthetic eval plus real-phone spot checks. Do not propose photo collection again.
- **Gallery events (owner's idea, 2026-11-13):** map of Indian galleries + weekend events (done #64); gallery members log in and upload artworks with rights confirmation (next); palette + skeleton extraction and matcher indexing of uploads (after).
- **ArtLens-1:** our own ~20M-param model, random init, trained only on CC0 museum images (200k+, crop-to-whole learning, free Kaggle GPUs). Improves the shortlist alongside visual words; ships only if it beats them by 5+ points.
- **Cut:** signature model, on-device model, text generation. Catalog capped at 50k curated works until gates pass.
- **Week 1:** merge CI, then match-coverage check, duplicate groups, uint8 descriptors — each its own branch.
- **Targets (now measured synthetically):** full ≥95%, angled ≥90%, screen ≥85%, partial ≥70%, zoomed (≥¼ visible) ≥60%, wrong match ≤1%, p95 <1.5 s.
- **Images:** only open-access museum collections (Met, AIC built; NGA, Rijksmuseum next; Smithsonian optional).

**Why:** three backend phases had no app and zero real photos; the original model plan was too small and on the wrong hardware.

**How to apply:** follow this order unless the user changes it. The full plan is to be written into `docs/MASTER_PLAN.md` on branch `docs/corrected-plan`; once that is merged, treat the repo file as the source of truth. Related: [[branch-per-issue]], [[pr-description-format]]
