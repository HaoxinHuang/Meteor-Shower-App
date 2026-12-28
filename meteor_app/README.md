# Meteor app — find, check by eye, copy; place the meteors on a base picture

Start: double-click `start_app.bat` (or `python app.py`). The page opens in the browser at `http://127.0.0.1:8765/`
(the next free port if 8765 is taken). Or `python start_window.py`: the same app in a window of its own, without a browser.
For other people there is a packed version that needs no Python, see "The packed app". The server listens on this PC only. It needs Python 3.13 with the
packages of `requirements.txt`.

New in version 1.3 (a slider that makes all meteors alike in brightness; the same white balance for all cameras, temperature and tint): [docs/version_1_3.md](docs/version_1_3.md).

New in version 1.3.2 (meteors on stitched arch panoramas; faint tails are kept; one meteor seen by two cameras is shown once; mouse wheel and dragging in the check by eye): [docs/version_1_3_2.md](docs/version_1_3_2.md).

New in version 1.3.1 (long meteors are followed to their real ends; zoom in the check by eye): [docs/version_1_3_1.md](docs/version_1_3_1.md).

New in version 1.2 (the search is 6 times faster, the slow stages 2 to 25 times, with the same results; a test of the whole app with `python selftest.py`; a version for Macs with an Apple chip, tested on a MacBook Air M1 with 8 GB on 2026-12-24). Versions 1.2.1 to 1.2.3 repair small faults found in that test, 1.2.4 is the first public version (same program, with its licence): [docs/version_1_2.md](docs/version_1_2.md), section 7.

New in version 1.1 (all RAW cameras that LibRaw reads, 35 meteor showers, colour of the glow, pictures at the sliders, an AI assistant can drive it): [docs/version_1_1.md](docs/version_1_1.md).

## The steps on the page

The app is one page. A menu on the left lists the stages; each stage has its own panel. A running job (scan,
search, lenses, base, build, export) shows in a bar at the bottom of the window on every stage, with its
progress, a Log button and Stop.

```text
1 Photo folder   type it or Browse…; results folder default meteor_app\runs\<folder name>
        ▼
2 Scan           camera data of every picture: cameras, times, preview sizes, sessions,
                 unreadable files and why, warning when two bodies of one model are mixed
        ▼
3 Search         the meteor finder v1.2 through finder_job.py, in its own process:
                 live log, frame counter, Stop; "Continue the search" reads only the frames not read yet
        ▼
4 Review page    frame before | frame | frame after, keys M / N / U (verdict and next), ← →, F whole frame,
                 mouse wheel zooms at the mouse (also O / I, − and + below the picture, Ctrl + wheel, two fingers),
                 dragging moves all three pictures together, Z or 100 % brings back the normal picture,
                 B / D brightness, C comment; filters (verdict, camera), sort (time, faint first, short first)
        │
        └─ every verdict goes at once to app\review.json and meteors.csv (keep, note "eye: M/N/U")
        ▼
5 Copy…          originals of the chosen frames (default M and U), unchanged, RAW + JPEG,
                 to <photo folder>_filter; sizes checked against the originals
```

A search that runs longer than about 30 min (estimate from the scan) gets a job record through
`job_note.ps1`, updated when it ends.

## Language

The list at the top right of the page and of the review page switches between English, 中文 and 日本語. The browser keeps the choice, and it holds for both pages. The settings, verdicts and results do not depend on it.

In Chinese and Japanese the well-known stars of stage 6a have their local names (织女星, ベガ); the English name works too. These stay English: the job log, the check pictures, the tables (`meteors.csv` and the others) and the suggested file names. A message of the program that has no translation is shown in English.

The translations were written by Claude and not checked by a native speaker. All of them are in `web\lang.js`, one entry per text: English, Chinese, Japanese. After a change of any text of the pages run `python check_lang.py`: it names every text without a translation (needs node).

## Stages 5–6: place the meteors on your base picture

Stages 5, 6a, 6b and 6c of the menu (the old address `/compose` opens the same page): 5 lenses, meteors from the RAW files and their sorting, 6a base picture, 6b quick test of the glow, 6c meteors on the picture (in the method notes these are steps 2, 4 and 5, then 3, then the filters of 5 with 6). After an update, close every window of the app first, then start it again: a copy that is still running keeps its port, and the new one then opens on the next port. It works on a results folder whose search you have checked by eye; the meteors marked M (and U) are used. Method, equations and test results: [docs/steps_2_6.md](docs/steps_2_6.md).

Stage 6b is a quick test of the glow. It places only the brightest meteors (30 by default, by light per degree of trail) among those the filter of 6c keeps, with the glow sizes you set, in about 10 s. Use it to try glow sizes before the full build: when you move a glow size, the same meteors are shown with the new glow after 1–3 s (a few seconds more the first time, while the helper processes start; they end after 5 min without use). It uses the full layer's brightness scale, so the test looks as the full layer will with the same settings; before the first full build of a base the scale is estimated and the look is approximate. The strengths, brightness, stretch and glow sizes are shared with 6c. ◀ ▶ centre the picture on each test meteor. While a test or a build runs, the picture keeps the last one and changes when the new one is done.

Stage 6c has the controls on the left and the picture on the right (6b uses the same layout): drag to move, mouse wheel to zoom, double-click for 100 % (again: whole picture). Below 100 % the picture is an approximate overview; at 100 % and more it is exact. The meteor filters (shower, length, faintest share, cameras, nights, one view per meteor seen twice, frame edge), the strengths of trail, core glow and halo glow, the white balance (the same for all cameras, temperature and tint for all or for one), the uniform brightness, the brightness and the stretch all show at once, with the count of meteors on the picture. Only the two glow sizes need Build the layer again: about 15–20 s for 900 meteors, a few seconds more the first time on a base picture. The first build saves every meteor's place and its denoised trail in `compose\state` (about 110 MB per base picture, kept for the two newest base pictures); later builds and tests only make the glow. The app makes these files again by itself when the base picture, the lenses, the measurements or the code change, and you may delete the folder at any time. The brightness scale is set by the meteor trails alone, so a new glow size changes only the glow, not the brightness of the trails (builds before 2026-12-20 16:45 rescaled everything with the glow size). Write the 16-bit TIFF layer writes the meteors shown, as shown, plus a list of them (.json). Its file name: type one (for example `geminids` and, after switching the filter, `others`), or press Suggest for a name from the filter (`geminids_120meteors`); left empty, the name lists the settings. The page asks before it replaces a file of the same name.

```text
2 Lenses       one lens per camera from its own stars (fisheye or rectilinear, focal length)       ~2 min
        │       (refused unless at least half of the bright stars are found where the lens puts them)
        ▼
4 Measure      every meteor frame: pointing from its stars, meteor cut from the RAW data (linear)  ~5 min / 850 frames
        ▼
5 Sort         Geminid or not, length in degrees, meteors seen by two cameras                    seconds
        │       (camera clock offsets found from the meteors both cameras saw)
        ▼
3 Base (6a)    your edited picture → sky coordinates from its stars, tile by tile                ~10 s – 1 min
        │       blind, from patterns of four stars (also panoramas); if that fails: "Show it", click two stars, name them
        ▼
  Test (6b)    the 30 brightest meteors only; a new glow size shows after 1–3 s                  ~10 s
        ▼
6 Build (6c)   every meteor marked M or U placed by the stars near it, approved double glow,     ~15–35 s / 880 meteors
        │       each kept on its own (about 1–2 GB on disk, more with wide glows)
        ▼
  Watch (6c)   choose the meteors, strengths, colours, brightness, stretch: the picture changes at once  0.1–0.8 s
        ▼
  Export       one 16-bit TIFF of the meteors shown, on black or transparent, same size as the base
                                       → compose\<your name>.tif (or meteor_layer_<n>meteors_*.tif) and a .json list
```

In Photoshop: put the TIFF as a layer above the base. Black background: set the blend mode to Screen. Transparent background: Screen gives the same picture as the black one; Normal also works, with coloured meteors a little darker over bright parts of the picture. Everything goes to `compose\` in the results folder; the base picture is only read. The same steps run from the command line: `python compose_job.py lenses|measure|select|base|quick|layer|export --output <results folder> ...` (see the top of `compose_job.py`).

## Saved results: pick the folder again and go on

Everything is saved in the results folder as it happens: the scan (`app\scan.json`), the search, the review
pictures and every verdict. `runs\index.json` remembers which results folder belongs to which photo folder
(also a results folder of your own choice). When you pick a photo folder again, the page finds its results and
says so ("Saved results found for this folder …"): you go on where you stopped, without scanning or searching.
Nothing is written into the photo folder.

When you pick the folder, the app also counts its files by type and compares them with the saved scan. If files
were added or removed since (for example a download that went on), it says so: scan again, then search again.
Only the new frames are read, and the verdicts are kept.

## An AI assistant drives the app

The page is only one way to use the app: every button sends a request to the server, and another program can send the same requests. `package\guides\AI_GUIDE.md` holds them in order, written for an AI assistant that can run commands on the PC. It is in the packed app. The window shows what the assistant does, and the person can take over at any time. The app sends nothing to the internet, but an AI service on the internet sees the small pictures that it opens.

## The packed app (for other people)

`package\dist\Meteor-App-1.3.2-windows.zip` holds every function of this app as a Windows program. Python is not needed. It opens
in its own window. Results go to `C:\Users\<name>\Meteor App\<photo folder>`, settings to `%LOCALAPPDATA%\MeteorApp`.
Guides in three languages are in the ZIP.

```text
python package\build.py
        ▼
Copy the scripts, the finder and the shared modules to a work folder
        ├─ of overlay_soft.py and overlay_meteors.py only the functions that the app uses, unchanged
        ├─ four small changes, only in the copy (PATCHES)
        └─ an import that is not packed → stop
        ▼
PyInstaller: Meteor App.exe (the window) and meteor_worker.exe (runs the scripts)
        ▼
Search every file for private paths of this PC
        ├─ one found → stop, no ZIP
        ▼
package\dist\Meteor-App-<VERSION in app.py>-windows.zip
```

After a change of the app: build again, unpack the ZIP somewhere, start `"Meteor App.exe" --no-window`, then run
`python package\test_package.py <address> <photo folder> <work folder> <base picture>` (10 to 15 minutes; every stage). Do the same with
`python start_window.py --no-window`, and compare: `python package\test_package.py --compare <results 1> <results 2>`.

The window: pywebview (in `package\window_lib`) shows the page with WebView2, which is part of Windows. A window made with
Microsoft Edge itself was tried first and dropped: Edge signed in with the Windows account by itself and began to sync.
Without WebView2 the page opens in the default browser, with a small window to end the program.
`Meteor App.exe.config` is needed: Windows marks files from a downloaded ZIP, and without this file .NET refuses to load the window
package. To test that case, unpack the ZIP with the Windows Explorer after a real download, or mark the files (`Zone.Identifier`).

## Files

| file | what it does |
|---|---|
| `app.py` | web server, one background job at a time, verdicts, review pictures on demand |
| `finder_job.py` | scan / run / strips / copy; wraps `..\meteor_finder` without changing it (see its top) |
| `fastframes.py` | the search up to the streaks, faster: reading the photos, sky rating, comparison with the neighbours, star motion, list of the photos, the worker processes. It replaces the finder's functions when it is imported; the results are the same |
| `fasttests.py` | the steps after that, faster: joining and labelling the streaks, pixel tests, contact sheets; keeps the results of the tests |
| `workers.py` | what a worker process does first (runs on the fast cores of the processor) |
| `colour.py` | white balance of the meteors: the camera's setting taken out, temperature, tint |
| `cameras.py` | pictures and camera data of any camera: RAW files without a large preview are developed, sensor width, JPEG and TIFF frames for stage 5 |
| `showers.py` | the 35 showers of the IMO calendar 2026 and the test whether a meteor fits one |
| `verdicts.py`, `fileput.py` | the marks M / N / U, also many in one request; replacing a file safely when another program reads it |
| `strips.py` | review pictures (same crop and stretch as the finder's contact sheets), their zoom, the cut-out around another place, and the whole-frame view |
| `verdicts.py` | review.json ↔ meteors.csv |
| `web\index.html`, `web\main.js`, `web\viewer.js`, `web\review.html`, `web\app.css` | the page with the stage menu, its script, the zoomable picture of 6b and 6c, the review page |
| `start_window.py`, `web\window.js` | the app in a window of its own; links that open a tab in a browser open a second window |
| `selftest.py` | runs every stage on small artificial photos and writes a report: `python selftest.py --report <file> [--no-window]` |
| `mac.py` | what is different on a Mac: folders, choosers, menu |
| `dialog.py` | the folder and file choosers, in a process of their own |
| `local.json` | only on this PC, never packed: the script that writes the job records |
| `package\` | makes and tests the packed app for other people; its guides in three languages. For Macs: `build_mac.py` (made on Windows from the parts in `mac_parts\`), `test_mac.py`, `sim_mac.py`. `github_copy.py` refreshes the copy of the source for GitHub |
| `web\lang.js`, `check_lang.py` | the texts in Chinese and Japanese with the language switch; the check that no translation is missing |
| `starpick.py`, `web\starpick.js` | picking stars by hand: overview + zoom window, click snaps to the star's centre (step 6a; shared with the Photoshop add-in) |
| `compose_job.py` | steps 2–6: lenses / measure / select / base / quick / layer / export, and glowserver (the helper that keeps the workers of 6b running); meteor filters (shower, length, brightness, cameras, nights, edge); every meteor placed once, in three parts (trail, core glow, halo glow) |
| `meteorstate.py` | one meteor's block in two halves: place and denoised trail (saved in `compose\state`), then the two glows at the chosen sizes, moved to base pixels |
| `layerview.py` | steps 6b and 6c: each placed meteor kept on its own (full size and reduced copies); the picture of the chosen meteors for any part of the base; the 16-bit export |
| `skygeom.py` | lens families, RAW reading, star detection on RAW, blind and joint star solves, the test of a solution by the share of bright stars found |
| `refstars.py` | the dense star list `data\refstars.npz` from solved Olympus frames (made once), for the lenses and the RAW frames |
| `data\basestars.npz`, `.json` | the star list for the base picture: 82,790 stars to V 9, whole sky. From the HYG star database v4.0 (David Nash, https://github.com/astronexus/HYG-Database), licence CC BY-SA 4.0: keep this credit and the licence with the list and with any file made from it |
| `basemap.py` | step 3: base picture → sky, tile by tile (stars also found on 2× and 4× copies; wider tolerances where the picture is magnified); start from two picked stars (local map from the stars around a picked star); local star fit at each meteor |
| `starfind.py` | step 3: the star search on the base picture, faster; the method is described in `..\meteor_registration\stars.py` |
| `patterns.py` | step 3: blind start from patterns of four stars (no lens model, works on stitched panoramas) |

In a results folder: the finder's own output (`meteors.csv`, `streaks.csv`, `frames.csv`, `summary.md`,
`review\`, `run.log`, `work\`), plus `cameras.json` and `app\` (scan, candidates, verdicts, review pictures,
job logs, copy report). `work\tests.jsonl` and `work\tiles.bin` hold the results of the streak tests (about 215 MB for 10,000 photos), so that a new search tests only new streaks; they may be deleted. A new search of the same folder keeps the verdicts (matched by frame and streak end
points) and keeps the old table as `app\meteors_before_<time>.csv`.

## What the wrapper changes, and why

- Frames are grouped by camera body before sessions are formed, so that each frame is compared with frames of
  the same camera. Body = model (+ serial if any); when the frames of one model, in time order, keep switching
  between folders (at least max(10, 10 % of its frames) switches), each folder counts as a body. Folders of one
  body (card numbering rolling over, a part moved to another folder) stay one body.
- Copies of the same picture in other folders (same name, size, first and last 64 kB) are searched once.
  Scanning all of `F:\Geminid` finds 197: `Canon` (107, a subset of `cannon_1`) and `cannon_1_filter` (90).
- The finder's streak filters get each camera's own working scale. Test: the mixed folder gives exactly the
  union of the one-camera searches (73 of 73 streaks identical); without this the Sony lost one satellite join.
- Check on a whole night: `F:\Geminid\cannon_1` through the app gives the same 1419 streaks and 234 candidates
  as the earlier search with the finder alone.
- `app\candidates.json` is written next to `meteors.csv` for the review page.

## Known limits

See the page (section "Known limits"). In short: the search reads the RAW previews; cameras are
told apart by model only; a RAW file without a large preview is developed first and finds fewer faint meteors ([docs/version_1_1.md](docs/version_1_1.md)); untested on star trackers, telephoto lenses and moonlit skies; the Sony A7C II previews carry no focal length or lens name (step 2 finds it: 14.5 mm). Steps 2–6: the star list for the lenses and the RAW frames (`data\refstars.npz`) covers only the sky of the Olympus frames; the one for the base picture (`data\basestars.npz`) covers the whole sky; on a base below about 15 px per degree a few meteors near its most stretched part can be off by more than 5 px; the blind solve needs a field wider than about 5° (else click two stars); where a panorama is strongly magnified (the top of group02) its stars are soft and the map there is good to about 2–3 px, not 1 px; a meteor without enough stars around it in the base is left out; brightness is relative (sliders), not matched to the base's stars. A lens that is wrong only near the picture's edges can pass the test of step 2 (the log warns below 90 % of the bright stars).
