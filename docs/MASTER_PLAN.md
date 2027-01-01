# ArtLens Master Plan

The plan from here to a working product. Tasks are tracked as issues on the [ArtLens Roadmap](https://github.com/users/Kishor-git22/projects/4) board, grouped into [milestones](https://github.com/Kishor-git22/image-regonization/milestones).

## Goal

Point a phone at an artwork (full, angled, zoomed, partial or on a screen) and see the original image, the artist and the museum credit within about a second.

- **Our own AI:** our matching code, and ArtLens-1, fine-tuned from Meta's open DINOv2-small. No paid AI services.
- **Open-access images only:** works museums have released as public domain (CC0).
- **Free tools,** run on our own computers or a free server, for iPhone and Android.
- **Honest answers:** `match`, `candidates` or `no_match`, never a forced guess.

## Where we are (1 Jan 2027)

| | |
|---|---|
| Catalog | 10 046 CC0 works from The Met and AIC, all indexed |
| Matcher | ArtLens-1 alone when very sure; else pHash for near-identical copies, or a visual-words and ArtLens-1 shortlist → SIFT + RANSAC proof |
| Recall (synthetic views) | full 99.5%, angled 100%, screen 100%, partial 95%, zoomed 78%; 0 wrong answers in 1,600 |
| Speed | Typical scan (p50) 99 ms, slowest 5% (p95) 1,309 ms, in the latest evaluation run |
| Engineering | Staged CI with security gates and a 90% coverage gate; automatic releases (v1.89.0); project board |
| Not done yet | The move to our own server (#531); the 200k+ training set (#31) |

## Mistakes so far, and the fixes

| # | Mistake | Fix |
|---|---|---|
| 1 | Three phases of backend work and no app | Build the app next, before more matcher work |
| 2 | Every accuracy number is synthetic | The evaluation covers harder views (cluttered, old camera), and every change is spot-checked on a real phone through the activity log. No labelled real-photo test set is collected (decided 13 Nov 2026) |
| 3 | Our own model was planned as a replacement, on too little data, on a Mac | **ArtLens-1** works alongside visual words. The version in use was fine-tuned on the catalog images; training on 200k+ images is still planned (#31) |
| 4 | A signature model with no labels and 20–40 px signatures | Cut. A signature is treated as a zoomed detail |
| 5 | Aiming for 600k works while zoomed recall halved from 2k to 10k | Cap at 50k curated works until the gates pass |
| 6 | Targets nobody could hit (zoomed 80% from any crop) | The targets below, plus a "step back a little" hint in the app |
| 7 | Keypoints indexed at 512 px, so fine detail is missing | Higher-resolution keypoints (measured +22 points on zoomed) |
| 8 | A 4 096-word vocabulary that won't scale | Done: 32 768 words (measured: overall 82.4% to 86.9%, close-ups 33% to 45%). 64k is re-checked before growing well past 10k works |
| 9 | Descriptors stored as float32 though they are whole numbers | Store as uint8, about 4x smaller |
| 10 | Different artworks can "match" through a shared mount or frame | Reject matches that cover almost nothing; group duplicate records |
| 11 | Planned text-generation and on-device models | Cut. Show the museum's own text |
| 12 | Too much pipeline work for a product with no app | Pipeline work frozen until the app exists |

## Image sources

| Source | Status | Use |
|---|---|---|
| The Met | In use, CC0 verified | Catalog and training |
| Art Institute of Chicago | In use, CC0 verified (descriptions CC BY 4.0) | Catalog and training |
| National Gallery of Art | Planned; licence to verify when added | Catalog and training |
| Rijksmuseum | Planned; free API key; licence to verify | Catalog and training |
| Smithsonian Open Access | Optional | Training |

The **catalog** is the up-to-50k works people can scan. The **training set** for ArtLens-1 is the catalog images so far; 200k+ images are planned (#31), and they need not all be scannable. Open Art Images is excluded: no bulk API or licence terms.

## The plan: 12 weeks, two tracks

| Weeks | Milestone | Main track | ArtLens-1 track | Exit gate |
|---|---|---|---|---|
| 1 | Matcher safety and CI | Coverage check, duplicate groups, uint8 descriptors, this plan | — | 0 false matches on the 400-query evaluation |
| 2–4 | Thin phone app | Camera → scan → result (original, matched region, artist, credit); not-sure screen; small uploads, long timeouts and a wait-for-signal queue for weak networks | NGA and Rijksmuseum loaders; 200k+ training images | A real scan works on iPhone and Android |
| 5 | Hard conditions | `oldcam` views in the evaluation; scans timed on throttled 2G, 3G and 4G | Training code; prototype on the Mac | Old-camera and network numbers recorded |
| 6–8 | Matcher fixes | In the order the evaluation dictates: higher-res keypoints, larger vocabulary, verify top 30, robustness to blur, noise and low resolution | Full training on Kaggle; measured against visual words | Targets met, or the gap explained |
| 9–10 | Catalog to 50k (not planned, #26: it stays at about 10k) | 50k curated works | Ship ArtLens-1 if it passes its gate | Targets hold at 50k |
| 11–12 | Polish and harden | Result screen; auto-start, remote access, backups | — | Demo: 50 real artworks, 45+ right, no wrong match |

### Targets

Measured on the synthetic evaluation (full, angled, screen, partial, zoomed, cluttered and old-camera views), with every change also spot-checked on a real phone. Synthetic views flatter the matcher, so real galleries may score lower.

| View | Target |
|---|---|
| Full | ≥ 95% |
| Angled | ≥ 90% |
| Screen photo | ≥ 85% |
| Partial | ≥ 70% |
| Zoomed, at least a quarter visible | ≥ 60% |
| Wrong match shown | ≤ 1% |
| p95 scan time on the phone | < 1.5 s on Wi-Fi or 4G |
| Old or low-quality camera, all views | within 10 points of a modern phone |
| Scan on 3G (about 1 Mbit/s) | < 4 s |
| Scan on 2G / EDGE (about 150 kbit/s) | < 12 s, never a silent failure |

## Guided framing

Many art visitors don't like taking photos, so the app guides the framing instead of expecting a good photo.

- **Portrait and Landscape frames:** buttons in the top-right corner switch the frame shape to suit the artwork.
- **Auto:** the frame finds the artwork in the camera view and fits itself to it, then says *"The frame is perfect, please scan"*. Auto-capture, which takes the photo by itself, is done (#17).
- Auto has to look at the live camera view many times a second. That needs a development build with a frame-processing camera (react-native-vision-camera), because Expo Go cannot analyse the preview. Portrait and Landscape work in Expo Go now.

### App steps (owner's requests, 17 Nov 2026; under #27; all done)

1. **Steadier frame (#126):** in Auto and hands-free, the frame stays still while the phone is held still and moves only when the artwork really moves (a lasting shift, not the detector's wobble).
2. **Zoom (#127):** pinch to zoom in Portrait and Landscape; automatic zoom in Auto and hands-free so the artwork fills the frame; the zoom level shown in every mode (0.5×, 1.0×, 1.1×, 1.5×, 2.0×).
3. **Nearest match (#128):** when nothing matches, say so and show the closest artwork we have, clearly marked "it may not be the same", never as a match.

## Gallery events

Galleries across India hold shows, usually over a weekend (Friday to Sunday). ArtLens lets visitors find them, and lets galleries put their own artworks into the app.

1. **Map of galleries** (done, #64): a Gallery button opens an animated map of India. Every gallery is a pin; galleries with events on now or coming up are highlighted. Each gallery lists its events as On now, Upcoming or Past. Sample galleries for now.
2. **Gallery members upload artworks** (done, #72): a gallery's own members log in and add events and artworks, only for their gallery. They pick up to 10 photos from the phone and fill a preview card for each (Title, Artist and Medium are required). They must confirm they own the rights before saving.
3. **Our own recognition of uploaded artworks** (done, #75): after saving, the backend extracts each artwork's colour palette and its skeleton (an edge sketch), and adds it to the matcher. Visitors can scan it from anywhere, and the result shows the gallery, the event, the palette and the skeleton.

Uploaded images are not CC0: the database accepts them only with the member's rights confirmation, recorded with who confirmed and when.

## Hard conditions: old cameras and weak networks

Many visitors have an old phone, and many galleries have thick walls and poor signal. ArtLens has to work for them, not only on a new phone on Wi-Fi.

### Old or low-quality cameras

Expect 5–8 MP sensors, weak or no autofocus, noise, blur, low light, scratched lenses and heavy JPEG compression.

- **Measure it:** add synthetic `oldcam` views to the evaluation (blur, sensor noise, 640 px resolution, heavy JPEG, low light, colour cast), and check on an older phone when one is at hand.
- **Help the user in the app:** tap to focus, a torch button, and a sharpness check that asks for a steadier photo instead of sending a blurred one.
- **Matcher (weeks 6–8, if the numbers call for it):** extract keypoints at more than one scale, and tune for blur and noise. The "not sure" screen stays the safe answer: a poor photo must never produce a wrong match.

### Weak networks (2G, EDGE, 3G, unstable 4G and 5G)

Gallery rooms may have only E, E+ or 2G/3G coverage, or a signal that comes and goes.

- **Small uploads:** the app shrinks and compresses each photo before sending it (768 px on the long side, about 60 KB), not the 3–8 MB the camera produces. On a weak connection it sends a smaller version first.
- **Patient, visible waiting:** long timeouts, a progress indicator, and automatic retry with backoff. Every failure gets a clear message, never a silent spinner.
- **Wait for signal:** with no connection, the photo is kept on the phone and scanned automatically when signal returns.
- **Small results:** the result screen loads a reduced image first and the full original only on request; recent results are cached.
- **Measure it:** time scans with throttled 2G, 3G and 4G profiles (Android emulator and the iOS Network Link Conditioner), and record the numbers in the KPI report.

## ArtLens-1: our own model

- **What:** Meta's DINOv2-small with its last four layers fine-tuned on CC0 museum images only.
- **Learns:** a zoomed detail or cropped half must land beside its full artwork.
- **Role:** improves the shortlist, and answers alone when it is very sure. Otherwise geometry decides.
- **Why it is in use:** on held-out photos it recognised as many as visual words alone (176), with 0 wrong answers instead of 1, and a "no match" came faster (median 1,071 → 660 ms).
- **Gate for the larger training (#33):** it must beat visual words by 5+ points on real photos.
- **Compute:** prototype on the Mac; full runs on free Kaggle GPUs.

## Decisions log

| Date | Decision | Why |
|---|---|---|
| Nov 2026 | Retrieval + geometric proof, not a classifier | New works need no retraining; answers are provable |
| Nov 2026 | Tile vectors rejected | Every layout (5–54 points per artwork) made partial and angled worse |
| Nov 2026 | Visual words as the shortlist | Synthetic overall recall 44% → 72%; wrong answers 6 → 3 |
| Nov 2026 | Duplicates grouped by pHash + inliers + coverage | 48 real pairs covered ≥ 98% of each other; 12 look-alikes covered 0% |
| 11 Nov 2026 | App first; real photos gate every decision; ArtLens-1 as a parallel track | Review after Phase 1c |
| 11 Nov 2026 | Keep release v1.0.0 | The number is a label; the repo is private |
| 12 Nov 2026 | Old cameras and weak networks are product requirements | Many visitors have old phones; many galleries have poor signal |
| 13 Nov 2026 | No labelled real-photo test set; decisions use the synthetic evaluation plus real-phone spot checks | Owner's decision; collecting and labelling 500 photos is not worth the effort now |
| 13 Nov 2026 | Centre crops join the shortlist; cluttered photos join the evaluation | First real iPhone scan failed: background outvoted the artwork. Cluttered recall 51% → 94%, overall 68% → 77%, 0 wrong matches |
| 13 Nov 2026 | Gallery events: a map of galleries, member uploads, palette and skeleton | Owner's idea; galleries bring their own artworks, so ArtLens is not limited to museum CC0 works |
| 29 Dec 2026 | Visitors may send a photo that found no match: a yes for each photo, kept 90 days, reviewed only by the owner (#494) | Changes the 13 Nov decision: real failures show what to fix first |

## What the owner provides

- A free Kaggle account by week 6.
- About 50 GB of free disk for training images (an external drive is fine).
- An iPhone now; an Android phone, ideally an older one, borrowed when convenient, for Android and old-camera checks.

## Working rules

- One branch and one PR per issue; PRs carry the template, labels, milestone, project, a release-ready title and `Closes #N`.
- `make ci` passes locally before every commit.
- No third-party model weights except ArtLens-1's open DINOv2 base, and no AI services; CC0 images only.
- No matcher change is decided without evaluation numbers and a real-phone spot check.
