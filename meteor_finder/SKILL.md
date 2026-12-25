---
name: meteor-finder
description: Find meteors (shooting stars) in a folder of night-sky photos taken one after another by a camera on a tripod. Rates every frame's sky (dark, twilight, cloudy, no light), finds streaks that appear in one frame only, rejects satellites, aircraft, blinking aircraft lights, hot pixels and ground lights, copies the meteor frames (with their RAW files) to an output folder, names the best dark frame, and makes contact sheets for a check by eye. Use this whenever the user wants to find, count, sort or pull out meteor frames, shooting stars or fireballs from a night of photos (Geminids, Perseids, Quadrantids, any shower), or wants the darkest, sharpest sky frame of a night, even if they don't name this skill.
---

# Meteor finder: handover for Claude

You run a tested Python tool for the user. The user does not need to know Python. Your job:

1. Ask for the folders.
2. Check the computer.
3. Run the tool.
4. Check the result by eye.
5. Report in plain words.

Everything the tool needs is in this folder (the folder that holds this SKILL.md). Below, `<skill>` stands for that folder's full path.

## 1. Ask the user first

Never guess the folders. Ask, in one message:

- **Photo folder.** Where are the night photos? This can be a memory card folder such as `E:\DCIM\100OLYMP`. Subfolders are searched too.
- **Output folder.** Where should the results go? Suggest a new folder next to the photos, for example `<photo folder>_meteors`. It must not be the photo folder itself.
- **Copy folder (optional).** By default the meteor frames are copied to `<output>/meteor_frames/`. If the user wants them somewhere else (for example `<photo folder>_filter` next to the photos), use `--copy-to`. It must lie outside the photo folder.
- **Time range (optional).** If the card holds several nights or daytime shots, ask whether to search only part of it, for example only 13 Dec 02:00 to 05:30 (camera clock).

Tell the user two things:

- The photo folder is only read; nothing in it is changed, moved or deleted.
- The output gets copies of the meteor frames and their RAW files. Each meteor frame costs about 10 to 40 MB (JPEG plus RAW), so check that the output disk has room.

The tool works on this kind of input:

- Many frames from **one camera on a fixed tripod**, taken **back to back** (interval or continuous shooting). Each frame is compared with the frame just before and just after it. A tracking mount also works.
- **JPEG** (the camera's own JPEG is fine), or 8-bit TIFF/PNG.
- **RAW only** works through the JPEG preview that the camera stores inside each RAW file. This needs the Python package `rawpy` (ask before installing it). The preview is smaller and more compressed than the camera JPEG, so a few faint meteors are lost (see `VALIDATION.md`); RAW+JPEG is better. A preview under 1500 px is refused. Do not decode the RAW data itself: without the camera's noise reduction the search finds far fewer meteors.
- Single frames with long breaks between them (more than about 40 s, or 3 × the exposure + 10 s) cannot be searched. They are listed as single-frame sessions. The first and last frame of each session have only one neighbour; their meteors carry the note "only one neighbour frame", and they deserve a closer look.

## 2. Check the computer

```
python --version                     (3.9 or newer; on some Macs the command is python3)
python -c "import numpy, scipy, PIL; print('ok')"
python -c "import rawpy; print('ok')"   (only for folders with RAW files and no JPEGs)
```

If a package is missing, **ask the user before installing**, then run `python -m pip install -r <skill>/requirements.txt`. No other packages and no internet access are needed. No photo is uploaded anywhere.

Then run the self-test (about 20 s):

```
python <skill>/find_meteors.py selftest
```

It makes 9 synthetic frames holding a meteor, a satellite, a blinking aircraft and a bright-sky frame, then checks the labels. It must end with `self-test PASSED`. If it fails, stop and show the user the output.

## 3. Run the search

```
python <skill>/find_meteors.py run --input "<photo folder>" --output "<output folder>"
```

Add `--start "2026-12-13 02:00:00" --end "2026-12-13 05:30:00"` for a time range. The two frames just outside the range are read too, as neighbours of the first and last frame, but they are not searched.

How long it takes:

- About 0.3 s per frame per CPU core, but reading the files is often the limit. A memory card in a USB reader gives about 1 to 2 frames per second.
- 3000 frames take about 10 to 40 minutes.
- The log prints `N/M frames, ... about X min left`. Tell the user this estimate after the first progress lines.

For long runs, start the command in the background and check the log (`<output>/run.log`) now and then. Do not start a second run on the same output folder while one is running.

If the run is stopped (computer asleep, window closed), start the same command again. It continues where it stopped; the finished frames are kept in `<output>/work/frames.jsonl`.

Options (all optional):

| option | meaning | default |
|---|---|---|
| `--start`, `--end` | camera-clock time range | everything |
| `--max-sky 40` | sky level (0-255) above which a frame counts as twilight or moonlit; raise it (for example to 60) for a moonlit night | 40 |
| `--min-star-share 0.10` | a frame with fewer stars than this share of its session's good frames counts as cloudy and is not searched; between this and 0.4 it is *partly cloudy* and still searched | 0.10 |
| `--no-subfolders` | search only the given folder | off |
| `--no-raw` | copy only the JPEG, not the RAW file | off |
| `--copy-to DIR` | folder for the copies of the meteor frames | `<output>/meteor_frames` |
| `--no-copy` | copy nothing yet; copy with the `copy` command after the check by eye (recommended for a large folder, so that false frames are never copied) | off |
| `--workers N` | parallel processes; lower it if the computer becomes slow | cores - 1, at most 12 |

## 4. Check the result by eye (do not skip)

The automatic tests are good but not perfect. On the test card, in dark hours, 3 % of the "meteors" were false (noise next to a bright star, faint satellites). In the evening, with many satellites in sunlight, about two thirds were false. You can look at pictures, so check them:

1. Read `<output>/summary.md` first.
2. Open every `<output>/review/meteors_*.jpg`. Each row shows one streak:
   - Left: the frame before. Middle: the meteor frame, with two small yellow ticks just beyond the ends of the streak. Right: the frame after. The tiles are wide (about 4 trail lengths), so that a satellite's trail in the frame before or after is inside them.
   - **Meteor:** a straight streak only in the middle tile. Often brighter in the middle or at one end. Often thinner at the start. It may be white, green, blue or orange, but the colour stays the same along it.
   - **Not a meteor:**
     - the same streak also in the left or right tile, or a faint streak of the same direction further along the same line (satellite, aircraft). Look for this first: it is the most common false meteor, and it can be faint;
     - a dotted or dashed line, or red and white dots (aircraft lights);
     - a blob, a cross or a ring around a bright star (noise);
     - a bent or wavy line;
     - something on the ground or a tree;
     - a middle tile much redder or brighter than its neighbours (someone's torch or a car lit the scene);
     - several faint streaks in a frame whose left tile is empty (first frame after a break, note "only one neighbour frame"): often leftovers of stars.
3. For each false one, set `keep` to `no` in `<output>/meteors.csv` (the `id` column matches the `#` number on the sheet). Then run:

   ```
   python <skill>/find_meteors.py copy --output "<output folder>"
   ```

   This moves the frames that are no longer kept to `<output>/not_meteor_frames/`. Nothing is deleted.
4. Look at the `review/rejected_*.jpg` samples. If you see real meteors there, tell the user how many of the sample looked wrong; all rejected streaks with their reasons are in `streaks.csv`.

If there are many meteors (more than about 300), check all sheets if the user wants an exact count. Otherwise check a sample and say so.

## 5. Report to the user

Say in plain words:

- how many meteor frames and meteors were found, and how many you removed after the check by eye;
- where they are (`meteor_frames/`, `meteors.csv`);
- the best dark frame (`best_dark_frame/`, from `dark_frames.csv`). It is a good base picture if the user later wants to stack meteors onto one picture;
- how many frames were twilight, cloudy or had no light, and which sessions were not searched;
- what is uncertain. Faint single-frame streaks can be satellite flashes. Counts from sheets you did not check are not confirmed.

Keep the numbers you checked apart from the numbers you did not check.

## How it works (for explaining)

```text
Find the pictures; read time, exposure and ISO from the camera data
        ▼
Group into sessions (same settings, no break longer than max(3 t_exp + 10 s, 40 s))
        ▼
Measure star motion between frames: phase correlation in 24 tiles, median of up to 15 pairs of a session → v (px/s)
        ▼
One pass over all frames, at working scale (long side brought down to about 2000-4000 px)
        ├─ sky rating: sky level, number of stars, star width
        │     → dark / partly hidden / partly cloudy (searched) or twilight / cloudy / no light /
        │       exposure under 0.5 s (not searched)
        └─ streaks: R = G·L_i − max_d(G·L_(i−1), G·L_(i+1)),  d = ⌈v (Δt + t_exp)⌉ + 1
        ▼
Streak = connected group with R > 3σ, length ≥ 12.5 px, length/width ≥ 5 (working px)
        ▼
Labels, first match wins:
        ├─ no neighbour frame / sky not dark
        ├─ static: same place and direction in ≥ 2 other frames within ±50 frames
        ├─ moving: a streak in frame i±1 (on the same, gently curving track) or i±2 (same straight line),
        │     centre k·L·Δt/t_exp further on (satellite, aircraft)
        ├─ ground/cloud: star density around the streak < 0.3 of the frame mean
        ├─ moving (faint): in D = frame(i±k) − frame(i), k = 1, 2, with the stars of frame i masked,
        │     a bump as long as the trail on the same line ≥ 0.35 of the own trail's depth
        │     and ≥ 4 × the spread of the same search on 8 parallel lines
        ├─ blinking lights: ≥ 6 flashes along the trail, or ≥ 3 flashes and a red/white colour change
        └─ meteor
        ▼
Copy meteor frames + RAW; contact sheets; summary
```

Symbols:

- $L$: linear light, the mean of R, G, B after undoing the sRGB curve.
- $G$: Gaussian smoothing over 0.7 px.
- $\max_d$: the largest value within $d$ px. It covers the stars' motion between frames, so stars cancel and only new light stays.
- $\sigma$: the noise of one frame, measured from the difference of two frames in 32 px cells.
- A satellite or aircraft moves at a nearly constant angular speed $v$. It draws a trail of length $L = v\,t_{exp}$, and in frame $i+k$ the trail's centre is $k L \Delta t / t_{exp}$ further along the same track. On a fisheye the track bends: over a distance $s$ it turns by $\Delta\theta = \kappa s$ and moves sideways by $s\,\Delta\theta/2$, and the moving test allows for that. A meteor lasts less than a second and leaves nothing in the neighbour frames.

## Evidence (from the author's test card)

Camera: Olympus E-M1 III with an 8 mm f/1.8 fisheye, 5184 × 3888 px, Geminids 2026.

- **Self-test:** synthetic meteor, satellite, aircraft and bright-sky frames, all labelled right.
- **Dark hours (13 Dec 02:11–05:20, 1407 frames):** all 181 real meteors of an eye-checked list were found, plus one the list had missed; 191 streaks were called meteors, of which 6 were false and 3 uncertain.
- **RAW only (version 1.1, the same card's 6531 ORF files, read through their 3200 px previews resized to 2600 px):** 174 of the 183 reference rows of the dark hours were found (95 %); the 9 lost are faint. On the whole card 1419 rows were called meteors; a check by eye kept 685 (in 605 frames). The rest were mostly a light-painting session and satellites, which is why the eye check matters.
- **Evening (11 Dec 21:25–21:50, 125 frames, many satellites):** 23 streaks were called meteors; about 3 are meteors, 15 are false, the rest uncertain. This is why the eye check matters.
- Details and every change made during validation: `VALIDATION.md` in this folder.
- **Blinking-light rule:** calibrated on 193 eye-checked meteor candidates (0 flagged), on the aircraft `PC110164` (flagged), and on 60 long trails from the 11 Dec evening already rejected as moving (33 flagged; these are aircraft and satellites, and the moving test catches them first anyway).

## Limits

- Tuned on one camera and lens. Very different setups (a long telephoto, a tiny sensor, very short exposures under 2 s) may need a check of the sheets. Short exposures make more false streaks from trailed stars.
- Satellites: faint ones whose continuation is too faint to measure still pass, mostly in the evening and before dawn. A satellite that flashes for under a second cannot be told from a faint meteor.
- Lights on the scene (torch, car), and the first frame after a break in shooting, can give false streaks. The contact sheets show both clearly.
- The Geminid or other shower membership is not decided. It needs the lens calibration and a star catalogue, and the author's research code does that separately.
- Meteors shorter than about 25 px (full size) or fainter than about 3σ are missed. Meteors near the radiant are short, so a few of them are lost.

## Files in this folder

- `find_meteors.py`: the command-line tool (`run`, `copy`, `selftest`).
- `mf/exif.py`: finds the pictures, reads the camera data, builds the sessions.
- `mf/frames.py`: reads a frame at working scale, rates the sky, measures star motion.
- `mf/streaks.py`: the frame difference and the streak finder.
- `mf/filters.py`: the labels (static, moving, ground/cloud, continuation, blinking lights).
- `mf/review.py`: contact sheets and copying.
- `mf/selftest.py`: the synthetic test.
- `README.md`: for the human user. `VALIDATION.md`: test results. `requirements.txt`: the three packages.

## Output folder

| file | content |
|---|---|
| `summary.md` | counts, best dark frame, sessions |
| `meteor_frames/` | copies of the meteor frames, with RAW files |
| `best_dark_frame/` | the darkest, sharpest frame (and its RAW) |
| `meteors.csv` | one row per meteor: frame, time, ends (x0, y0, x1, y1 in full-size px), length, brightness, colour, `keep` |
| `streaks.csv` | every streak with its label and the reason |
| `frames.csv` | every frame: sky rating, stars, sky level, searched or not |
| `dark_frames.csv` | the 50 best dark frames |
| `review/` | contact sheets of all meteors and samples of each rejected group |
| `run.log`, `work/` | log and the resume cache (can be deleted after the run) |
