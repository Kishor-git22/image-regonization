# AI testers on phones: trial report (#447)

> **Phase 1 is done, the trial is not.** Two AI testers tried the website on 2 January 2027. The Android app has not been tested yet, and the owner has not decided yet whether to keep the testers.

Each AI tester plays a person with their own phone, uses the website or the app like a first-time visitor, and writes a report with screenshots. The question: is it worth keeping?

## What it does not replace

The API tests, the app and website tests, and the recognition checks (`artlens_ai.eval`) all stay. The testers see only screens: no status codes, limits, load, security, accuracy or scan time. Their phones have no camera pointed at an artwork, so they don't test recognition.

## Two tools

| | Website | App |
|---|---|---|
| Tool (both MIT, same author) | [web-agent-testers](https://github.com/pierridotite/web-agent-testers), version `7240358` | [mobile-agent-testers](https://github.com/pierridotite/mobile-agent-testers) |
| Runs on | The owner's computer, in phone-sized browsers | GitHub Actions, in [artlens-testers](https://github.com/Kishor-git22/artlens-testers), with emulators |
| State | Tried on 2 January 2027 | ArtLens brief, testers and workflow written, not yet in that repository and not yet tried |

Neither can block a pull request or a release here.

## What was run

| Phase | Testers | Version | Time | Claude usage |
|---|---|---|---|---|
| 1. Website | **Tom:** iPhone SE, Safari's engine, in a hurry | Local copy of the website, with the new Downloads layout (#663) | 1 min 21 s, 37 commands | about 105,000 tokens |
| 1. Website | **Amelie:** Pixel 7, Chrome's engine, phone in French and dark mode | The same | 1 min 22 s, 42 commands | about 112,000 tokens |
| 2. Android app, test build | Small phone with 200% text, camera refused first · tablet in Hindi on a weak network | Not run | | |
| 3. iPhone Simulator (if 1 and 2 are worth it) | Small iPhone with very large text · iPad | Not run | | |
| 4. Scanning a CC0 artwork (if 1 to 3 are worth it) | Not prepared: needs an emulator whose camera shows an artwork | | | |

Both used Claude Sonnet.

**Tom's first run does not count.** It used another 98,000 tokens. Safari's engine turned every address of the local copy into `https`, because the website's security header asks for that, so the pages had no styles. The copy for the second run left that one rule out. The real website is always on `https`, so it isn't affected.

## Findings

Claude compared every finding with its screenshot and with the code. **The owner has not checked them yet.** "Wrong" means the tester misread the screen, or reported something that is meant to be so. The same problem found by both counts once.

| Phase | Reported | Real | Wrong | Unclear |
|---|--:|--:|--:|--:|
| 1. Website | 7 | 3 | 2 | 2 |

| # | Finding | Found by | Result |
|--:|---|---|---|
| 1 | Some links are only 19 to 21 px high, such as "See it on the museum's website" and "All releases on GitHub" | Both | Real, minor |
| 2 | The chart on Models says "Busy" and "Part", the table below it "Cluttered" and "Partial" | Amelie | Real, minor |
| 3 | The arrow of the museum list on Artworks touches the field's right edge | Amelie | Real, cosmetic |
| 4 | The type buttons on Artworks keep the numbers of the whole catalogue while a search shows 1 artwork | Both | Unclear: may be meant that way |
| 5 | The start page doesn't say that the app is for Android only. Downloads says "no iPhone version yet" below the steps | Tom | Unclear: a choice for the owner |
| 6 | The "i" buttons are only 15 px wide | Both | Wrong: an invisible edge makes the area to tap 25 px wide, and the tool measures only the circle |
| 7 | A line on Releases ends in "…" on a small phone | Tom | Wrong: long lines are cut after two lines on purpose, with a link to the whole text |

Real findings become issues once the owner has chosen them. None is open yet.

Nothing stopped either tester. Both got through Downloads, a search, one artwork, the dashboard, Models and Releases, and saw no page that scrolls sideways.

## Decision

**Not made yet: keep, change or drop.** The owner decides after phase 2, or now if phase 1 is enough.

What phase 1 says:

- It found three small problems that our own tests did not report, and no large one.
- 2 of 7 findings were wrong. Each finding needs a look at its screenshot and the code.
- A run is short, but setting it up took longer than running it.

## Privacy and side effects

- **Website:** the reports and screenshots stay on the owner's computer. The testers used a local copy, which can't read the live numbers.
- **App:** the testers' repository and its run logs are public. Reports and screenshots are encrypted there, deleted after 14 days, and only the owner's private key opens them. Never commit a report or the key.
- **App:** the test phones use the real server. Each registers as a new phone, so it shows in the live numbers and the team page. The test build is for emulators, signed with Android's debug key, never with the release key, and sends no error reports.

## Run it again

**Website:** serve a copy of `website/` with `PORT=4199 node tests/serve.mjs`. For a tester with Safari's engine, first take `upgrade-insecure-requests` out of the copy's `vercel.json`. Then follow the tool's `test-site` skill with `http://127.0.0.1:4199/`, and tell the testers to download nothing and to leave the team page alone.

**App, once its files are in `artlens-testers`:** wake the server first; the run stops before any tester starts if the server doesn't answer. In a clone of that repository:

```bash
gh workflow run artlens.yml -f phase=android     # or iphone
gh run watch
bash scripts/collect.sh <run id>                 # needs the owner's private key
```

Then read `runs/<run id>/SUMMARY.md`, open each screenshot, and update the tables above.
