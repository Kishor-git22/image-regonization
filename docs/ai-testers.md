# AI testers on phones: trial report (#447)

> **Phases 1 and 2 are done and the findings are checked.** Two AI testers tried the website and two tried the Android app, all on 2 January 2027. Of 28 findings, 23 are real and 5 are wrong. The testers stay, in a changed way: see [Decision](#decision).

Each AI tester plays a person with their own phone, uses the website or the app like a first-time visitor, and writes a report with screenshots. The question: is it worth keeping?

## What it does not replace

The API tests, the app and website tests, and the recognition checks (`artlens_ai.eval`) all stay. The testers see only screens: no status codes, limits, load, security, accuracy or scan time. Their phones have no camera pointed at an artwork, so they don't test recognition.

## Two tools

| | Website | App |
|---|---|---|
| Tool (both MIT, same author) | [web-agent-testers](https://github.com/pierridotite/web-agent-testers), version `7240358` | [mobile-agent-testers](https://github.com/pierridotite/mobile-agent-testers) |
| Runs on | The owner's computer, in phone-sized browsers | The owner's computer, in Android emulators. Running them on GitHub Actions was planned and dropped |
| State | Tried on 2 January 2027 | Tried on 2 January 2027, on the owner's computer. Used from now on |

Neither can block a pull request or a release here.

## What was run

| Phase | Testers | Version | Time | Claude usage |
|---|---|---|---|---|
| 1. Website | **Tom:** iPhone SE, Safari's engine, in a hurry | Local copy of the website, with the new Downloads layout (#663) | 1 min 21 s, 37 commands | about 105,000 tokens |
| 1. Website | **Amelie:** Pixel 7, Chrome's engine, phone in French and dark mode | The same | 1 min 22 s, 42 commands | about 112,000 tokens |
| 2. Android app | **Small phone:** Android 16, 360 x 640 dp, text at 200%, dark mode, camera refused first | Test build of app 1.2.0 | about 11 min, 39 screenshots | about 125,000 tokens |
| 2. Android app | **Tablet:** Android 16, 1280 x 800 dp, in Hindi, on a weak network and with no network | The same | about 19 min, 67 screenshots | about 212,000 tokens |
| 3. iPhone Simulator (if 1 and 2 are worth it) | Small iPhone with very large text · iPad | Not run | | |
| 4. Scanning a CC0 artwork (if 1 to 3 are worth it) | Not prepared: needs an emulator whose camera shows an artwork | | | |

Both website testers used Claude Sonnet, both app testers Claude Opus. The token numbers come from the session's own logs, counted the same way for all four; Opus also uses more of the Claude plan for each token. The app testers' times run from the first screenshot to the finished report; the tablet's includes a restart of its emulator.

**Tom's first run does not count.** It used another 98,000 tokens. Safari's engine turned every address of the local copy into `https`, because the website's security header asks for that, so the pages had no styles. The copy for the second run left that one rule out. The real website is always on `https`, so it isn't affected.

**The app testers used a test server, not the live one.** The test build pointed at the owner's own test server and sent no error reports.

## Findings

Claude compared every finding with its screenshot and with the code, and proposed a verdict. **The owner got the list with a screenshot for each, and agreed with all 28 verdicts** on 2 January 2027. That includes the two that were left to the owner: 4 is wrong, 5 is real. "Wrong" means the tester misread the screen, or reported something that is meant to be so. The same problem found by both testers of a phase counts once.

| Phase | Findings | Real | Wrong |
|---|--:|--:|--:|
| 1. Website | 7 | 4 (1, 2, 3, 5) | 3 (4, 6, 7) |
| 2. Android app | 21 | 19 (8 to 26) | 2 (27, 28) |
| **Both** | **28** | **23** | **5** |

Of the 19 real ones in the app, 4 are major (8 to 11), 12 minor (12 to 23) and 3 cosmetic (24 to 26). None of the website's is major.

### Phase 1: website

| # | Finding | Found by | Result |
|--:|---|---|---|
| 1 | Some links are only 19 to 21 px high, such as "See it on the museum's website" and "All releases on GitHub" | Both | Real, minor. Fix: #697 |
| 2 | The chart on Models says "Busy" and "Part", the table below it "Cluttered" and "Partial" | Amelie | Real, minor. Fix: #682 |
| 3 | The arrow of the museum list on Artworks touches the field's right edge | Amelie | Real, cosmetic. Fix: #697 |
| 4 | The type buttons on Artworks keep the numbers of the whole catalogue while a search shows 1 artwork | Both | Wrong: it is meant that way |
| 5 | The start page doesn't say that the app is for Android only. Downloads says "no iPhone version yet" below the steps | Tom | Real: one word helps visitors with an iPhone. Fix: #697 |
| 6 | The "i" buttons are only 15 px wide | Both | Wrong: an invisible edge makes the area to tap 25 px wide, and the tool measures only the circle |
| 7 | A line on Releases ends in "…" on a small phone | Tom | Wrong: long lines are cut after two lines on purpose, with a link to the whole text |

Nothing stopped either tester. Both got through Downloads, a search, one artwork, the dashboard, Models and Releases, and saw no page that scrolls sideways.

### Phase 2: Android app

The two reports list 11 findings each. Three were in both, and two held a real and a wrong part, which are counted apart here: 21 in all.

"Code" in the third column means that the screenshots show only part of it, and that the app's code confirms the rest.

| # | Finding | Found by | Proof | Result |
|--:|---|---|---|---|
| 8 | After the camera is refused twice, "Allow camera" does nothing, and nothing says that the phone's settings can help | Phone | Code | Real, major. Fix: #686 |
| 9 | Without the camera, a visitor can't reach Galleries or Settings | Phone | Screenshot | Real, major. Fix: #686 |
| 10 | The answer to a scan saved without signal is lost if the app closes before it is opened | Tablet | Code | Real, major. Fix: #688 |
| 11 | With 200% text only one frame shape fits in the top row. Auto and Hands-free are out of sight, and the chosen name is cut | Phone | Screenshot | Real, major. Fix: #686 |
| 12 | "No camera found" shows for a moment at the start, although the camera works | Tablet | Screenshot | Real, minor. Fix: #686 |
| 13 | "No signal" stays on the camera page after the signal is back and the answer has come | Tablet | Screenshot | Real, minor. Fix: #686 |
| 14 | Settings speaks to developers ("The Mac's Wi-Fi address and port"), and the galleries' error shows the server's address | Both | Screenshot | Real, minor. Fix: #680 (Settings), #688 (the error) |
| 15 | Settings has no back arrow. Android's own Back works | Both | Screenshot | Real, minor. Fix: #680 |
| 16 | On a tablet held sideways the map is about two screens tall and hides the list of galleries | Tablet | Screenshot | Real, minor. Fix: #688 |
| 17 | Going back to the map loads it again, so a short loss of signal replaces it with an error | Tablet | Screenshot | Real, minor; seen once. Fix: #688 |
| 18 | The galleries page doesn't load by itself when the signal is back. "Try again" works | Tablet | Code | Real, minor. Fix: #688 |
| 19 | With 200% text the "Past" label of an event runs off the screen | Phone | Screenshot | Real, minor. Fix: #688 |
| 20 | With 200% text the Portrait hint loses its last words, "the frame" | Phone | Screenshot | Real, minor. Fix: #686 |
| 21 | With 200% text the tips on "No match" pass the edge of their card | Phone | Screenshot | Real, minor. Fix: #680 |
| 22 | White clock and icons on the cream pages "Camera access" and "No camera found" | Phone | Screenshot | Real, minor. Fix: #686 |
| 23 | Small areas to tap: 34 dp for a dot on the map, 44 dp for a frame shape. Android advises 48 dp | Both | Code | Real, minor. Fix: #686 (frame shapes), #704 (the dots) |
| 24 | With 200% text the waiting message lies over the hint, the zoom number covers a corner of the frame, and a dot of the map's legend sits above its text | Phone | Screenshot | Real, cosmetic. Fix: #686 (waiting message), #704 (the legend and the zoom number) |
| 25 | On a tablet, buttons, fields and cards run the whole width | Tablet | Screenshot | Real, cosmetic. Fix: #704 |
| 26 | The start picture is a blue "A" that doesn't fit the rest of the app. It has been there since the first version | Tablet | Screenshot | Real, cosmetic. Fix: #692 |
| 27 | The Settings gear and the back arrows are too small, at 40 dp | Both | Code | Wrong: an invisible edge makes the area to tap 56 dp. The same mistake as finding 6 |
| 28 | Scrolled text runs under the clock | Phone | Screenshot | Wrong: the page scrolls, and the text is cut off below the clock |

### Fixes

State on 2 January 2027. The app's fixes reach phones with Android 1.3.0, which is not published yet. No tester has tried the fixed app or website.

| Issue | Findings | State |
|---|---|---|
| #680 Settings and the "No match" tips | 14 (Settings), 15, 21 | Merged |
| #682 Photo type names | 2 | Merged |
| #686 Camera page | 8, 9, 11, 12, 13, 20, 22, 23 (frame shapes), 24 (waiting message) | Merged |
| #688 Saved scans and galleries | 10, 14 (galleries' error), 16, 17, 18, 19 | Merged |
| #692 Icon and start screen | 26 | Merged |
| #704 Tablet width, map dots, large text | 23 (dots on the map), 24 (the legend's dot, the zoom number), 25 | Merged |
| #697 Website links, museum list, the word Android | 1, 3, 5 | Merged |

So all 23 real findings are fixed and merged.

### What worked

The app never crashed. A scan made without signal was kept, also when the app was closed, and was sent by itself once the signal was back.

### Not tested

- **A real phone and its camera.** The emulators show a made-up room, so every answer the testers opened was "No match", as it should be.
- **A match in the app:** the page with the artwork's title, artist and museum, and the page with a few choices.
- **iPhone:** phase 3 was not run.
- **A gallery with an event on now or coming up.** Only past events were there.
- **Zoom**, and a scan with Auto or Hands-free.
- **Sending or deleting a photo, and saving in Settings:** the testers leave these alone on purpose.

## Decision

> **Decision, 2 January 2027: change.** The owner keeps the AI testers, but they are run by hand on the owner's computer, two at a time, before each new version of the app. The website gets a run only after a large change. They use a test server, and each run writes down its model and Claude usage. They don't run from `artlens-testers`, so the issue's two points about that repository and its sign-in are changed.

What the two phases say:

- **The app phase was worth it.** It found four major problems that our own tests did not report. Three of them leave a visitor stuck or lose an answer (8, 9, 10).
- **The website phase found little:** four small problems.
- **5 of 28 findings were wrong.** Two of them (6 and 27) are the same mistake: the tool can't see the invisible edge around a small button. Each finding needs a look at its screenshot and the code.
- A run is short, but setting up phase 1 took longer than running it. The two app runs used about 337,000 tokens, the two website runs that count about 217,000. That is the testers alone: preparing the runs, checking the findings and fixing them came on top, and was not added up.

The choices were:

| Choice | What it means |
|---|---|
| Keep | As the issue plans it: on GitHub, from `artlens-testers`. The ArtLens files still have to go there, and one run must succeed |
| Change | By hand on the owner's computer, two testers at a time, before a new version of the app. On the website only after a large change |
| Drop | No more runs. This report and the fixes stay |

**Why change:**

- The runs on the owner's computer gave the results above, without a second repository to look after.
- There the app can use a test server, so the live numbers stay clean. The workflow written for `artlens-testers` uses the live one.
- Before a next run: tell the testers about the invisible edges, and write down the model and the Claude usage straight away.

## What was done differently from the plan

| The issue asks for | What was done | What is left |
|---|---|---|
| Testers run from their own repository | They ran on the owner's computer. `artlens-testers` holds the tool, but not the ArtLens brief, testers and workflow | Nothing: the issue's point is changed |
| The Claude sign-in is stored there as a secret | The repository has a secret with the right name. No run has used it, so it isn't known to work | Nothing: it is no longer needed |
| Phase 1 on the public website | A local copy of it | Nothing |
| A person checks each finding | The owner agreed with all 28 verdicts | Nothing |
| Confirmed findings become issues | Seven issues cover all 23 real findings | Nothing |

## Privacy and side effects

- **Website:** the reports and screenshots stay on the owner's computer. The testers used a local copy, which can't read the live numbers.
- **App, phase 2:** the reports and screenshots stay on the owner's computer. The test phones used the test server, so they don't show in the live numbers.

## Run it again

**Website:** serve a copy of `website/` with `PORT=4199 node tests/serve.mjs`. For a tester with Safari's engine, first take `upgrade-insecure-requests` out of the copy's `vercel.json`. Then follow the tool's `test-site` skill with `http://127.0.0.1:4199/`, and tell the testers to download nothing and to leave the team page alone.

**App, on the owner's computer:** build the app with the test server's address and without a GlitchTip address, install it in two emulators, and give each tester the ArtLens brief and one persona of mobile-agent-testers.

Then open each screenshot, compare each finding with the code, write down the model and the Claude usage, and update the tables above.
