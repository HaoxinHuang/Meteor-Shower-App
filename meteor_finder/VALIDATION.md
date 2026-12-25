# Validation of the meteor finder (version 1.1, 2026-12-15)

Sections 1–7 test version 1.0 on the camera JPEGs. Section 8 tests version 1.1 on the same card's RAW files alone. Section 9 tests the star motion of version 1.2.

All tests ran on one memory card:

- Camera: Olympus E-M1 Mark III, 8 mm f/1.8 fisheye, 5184 × 3888 px, JPEG + ORF.
- Settings: 5–8 s exposures, one frame every 8–11 s.
- Night: the Geminids 2026, 11–13 Dec.
- Working scale 2: the frames are analysed at 2592 × 1944 px.

The reference lists come from an earlier, separate search of the same card (the author's research code, not included). Every candidate in its clean window was checked by eye there. For the numbers below, the doubtful cases were checked again with five-frame crops (frames i−2 … i+2).

## 1. Synthetic self-test

`python find_meteors.py selftest` makes 9 frames with a star field moving 0.8 px per frame. It adds four objects:

- a meteor (one frame);
- a satellite (four frames, constant speed);
- an aircraft (steady light with red and white flashes every 30 px);
- a bright-sky frame.

All six checks pass: each object gets the right label, the meteor frame is copied, and nothing else is called a meteor.

## 2. Clean window: 13 Dec 02:10:56–05:19:56, 1407 frames

Dark sky, Geminid peak, few satellites until about 05:00.

| | count |
|---|---|
| eye-checked meteors (reference) | 187 meteors in 188 rows (PC131472 was listed in two pieces) |
| of these, satellites on the five-frame check (05:05–05:20; their continuation lay outside the old crops) | 6 |
| **real meteors in the reference** | **181** |
| real meteors found by the tool | **181 (100 %)** |
| streaks the tool calls "meteor" | 191 |
| of these real: the 181, plus PC132146 (a real meteor that the earlier search had rejected as ground/cloud) | 182 |
| false: noise next to stars (PC131194 ×2, PC132069 small) | 3 |
| false: faint satellites (PC132472, PC132485 at x = 1154, PC132530) | 3 |
| uncertain by eye (PC131141, PC132000, PC132295) | 3 |

So 6 of 191 (3 %) are false and 3 (2 %) are uncertain. Of the 6 satellites in the reference, 4 are rejected and 2 are still called meteors.

The one frame that the first version missed (PC131679, a real meteor) was rated "cloudy": it had 22 % of the session's stars. Frames with 10–40 % of the stars are now rated "partly cloudy" and are searched.

## 3. Evening window: 11 Dec 21:25–21:50, 125 frames

Many satellites still in sunlight, aircraft, and a red light on the scene for a few frames. This is the hard case. All rows were checked by eye on the contact sheets.

| version | rows called "meteor" | false or doubtful |
|---|---|---|
| first version | 53 | about 45 |
| final | 23 | 15 false, 2 uncertain |

The 23 final rows:

| eye check | rows |
|---|---|
| possible meteors (PC110121 long trail, PC110148, PC110229 long trail) | 3 |
| uncertain: green trail in 4 pieces (PC110227), faint streak (PC110206) | 4 + 1 |
| faint satellites (continuation visible in the frames before/after) | 5 |
| first frame after a 2-minute break (PC110123): star residuals, only one neighbour frame | 4 |
| frames lit by a red light (PC110113, PC110118) | 4 |
| aircraft with a green light, pieces of a curved trail at the edge (PC110208) | 2 |

The aircraft `PC110164` (red and white flashes, the example that started this work) is rejected. It continues in PC110163 as "moving". Without that, the blinking-light test catches it with 14 flashes and a red-share spread of 0.09.

## 4. Blinking-light test calibration

- Features: `n_flash` is the number of local maxima along the trail that are more than 2.5 × the running median and more than 5σ above it. `red_spread` is the brightness-weighted spread of the red share r/(r+g+b) along the trail.
- Rule: `n_flash ≥ 6`, or `n_flash ≥ 3` with `red_spread ≥ 0.06`.

| set | flagged |
|---|---|
| 193 eye-checked clean-window candidates | 0 (highest values: 4 flashes; 3 flashes with spread 0.014) |
| aircraft PC110164 | yes (14 flashes, spread 0.087) |
| 60 long "moving" trails, 11 Dec evening (aircraft and satellites) | 33 |

## 5. What changed during validation, and why

| change | reason | effect |
|---|---|---|
| "partly cloudy" frames (10–40 % of the stars) are searched | PC131679, a real meteor, sat in a frame rated cloudy | clean window: 187 → 188 reference rows found |
| moving test allows a curved track in frame i±1 (turn up to 6° + 0.05° per px, offset as for constant curvature) | long aircraft trails bend on the fisheye and passed as meteors | evening: PC110130/131, PC110214 and others rejected |
| frame i±2 keeps the straight-line test | with the curved test, two Geminids on one radiant line two frames apart (PC132485, PC132483) looked like one moving object | no real meteor lost |
| continuation test on the frame difference D = frame(i±k) − frame(i), stars of frame i masked, null from 8 parallel lines | faint satellites were missed: the old test, on the star-subtracted image, dims faint trails, and its look-elsewhere noise was as high as a faint continuation | evening: about 20 satellites rejected; clean window: no real meteor lost |
| a "paired" test (trail in both i−1 and i+1 at the predicted places) | tried, then removed | it rejected 10–20 real meteors: the star-subtracted image has structure on scales of tens of px |
| pieces of one trail are joined from the longest piece, repeated, with the same curvature allowance | long trails were listed as 2–9 rows | PC110229: 4 pieces → 1; PC110208: 9 → 2 |
| the 2 frames next to `--start`/`--end` are read as neighbours | the first frame of a time range had no "before" frame | PC110113 now has both neighbours |
| contact-sheet crops show 2.2 trail lengths around the centre | a satellite's next trail lies 1.5–2 lengths away and was off the old crops | the satellite continuations are visible on the sheets |
| RAW files found by one listing per folder | the copy step listed the card folder (7000 files) once per frame: 17 min for 172 frames | now seconds |

## 6. Not tested

- Other cameras, lenses, sensor sizes, and exposures shorter than 5 s or longer than 8 s.
- Moonlit nights, light-polluted skies.
- TIFF or PNG input; folders with subfolders; files without camera time.
- RAW formats other than Olympus ORF (for example Canon CR3, Nikon NEF, Sony ARW). Their previews differ in size and compression.
- Runs longer than 1407 frames in one go on JPEGs (the RAW run of section 8 had 6531 frames).
- The Mac and Linux file systems (developed on Windows).

## 7. Speed (this PC: 28 cores, 12 workers, card in a USB reader)

| step | time |
|---|---|
| frame pass | 1407 frames in 4.5 min, limited by reading the card (about 70 MB/s) |
| pixel tests | about 80 s for 200 candidates |
| contact sheets | about 30 s |
| copying 172 frames + RAW (5.3 GB) | about 1 min (estimated from 100 MB/s card reads; not timed after the fix) |
| second run on the same output folder | the frame pass is reused: about 2 min in all |

## 8. RAW-only folders (version 1.1, 2026-12-15)

Input: the ORF files of the same card (6531 files, 11–15 Dec), with no JPEGs. The score uses the clean window of section 2. The reference there has 183 rows: the 181 real meteors, the second piece of PC131472, and PC132146.

### How to read a RAW file

Three ways were compared on the clean window.

| how the RAW file is read | analysed at | found (of 183) | extra short streaks |
|---|---|---|---|
| JPEG preview stored in the ORF, full size | 3200 × 2400 | 175 | 39 |
| **same preview, resized to a 2600 px long side (chosen)** | 2600 × 1950 | **174** | about 12 |
| RAW data decoded by LibRaw at half size | 2620 × 1956 | 107 | not counted |

- **Why resize the preview.** The length cut (12.5 working px) and the noise cells (32 working px) were tuned in working pixels. In the JPEG test one working pixel is 2 camera pixels. At 3200 px one working pixel is 5184/3200 = 1.62 camera pixels, so the length cut is 19 % shorter on the sky and more short noise streaks pass. At 2600 px a working pixel is 5184/2600 = 1.99 camera pixels, as in the JPEG test. Rule: a preview with a long side between 2600 and 4000 px is resized to 2600 px. A larger preview is halved, as a JPEG is. A preview under 1500 px is refused.
- **Why not decode the RAW data.** The decoded data has no camera noise reduction. Its noise is white, so the brightest pixel near a streak lies far above the sky, and the streak statistic of the sky has a median of about −3.9σ. Meteors break into pieces shorter than the length cut. Blurring by 0.7–1.4 px before the search recovered only 9 of 16 tested misses. The small frame-to-frame brightness changes (about 1.5 %) were not the cause.
- **Camera data** come from the preview's own EXIF header: time to the second, exposure, ISO, f-number, focal length.

The 9 meteors lost with the 2600 px preview: PC131356, PC131382, PC131679, PC131768, PC132005, PC132037, PC132107, PC132196 (not found), and PC132263 (called "moving (faint)"). The preview is smaller and more compressed than the camera JPEG, so about 5 % of the meteors are lost. RAW+JPEG is better when the camera allows it.

### Full run on 6531 ORF files

- Sky states: dark 5016, dark but partly hidden 1093, twilight 254, partly cloudy 90, exposure too short 77, cloudy 1.
- 15 551 streaks; 2153 pixel tests; 1419 rows called "meteor", in 845 frames.

One fault showed up and was fixed:

| fault | cause | fix |
|---|---|---|
| the run stopped with a MemoryError (19 GiB) | daytime test frames on 15 Dec 08:08–08:52 had exposures down to 1/1600 s. The continuation test looks up to $T = 2\lvert k\rvert L\,\Delta t/t_{exp} + L + w$ along the track, and $\Delta t/t_{exp} \approx 1600$ made $T$ millions of px | $T$ is capped at the picture diagonal, and frames under 0.5 s get the sky state "exposure too short" and are not searched |

### Check by eye of all 1419 rows

The 119 contact sheets were split among 9 helpers. Each row got one verdict: meteor, uncertain, or not a meteor. "Not a meteor" was used only when the helper was fairly sure. Meteor and uncertain rows are kept.

Accuracy on the clean window: of the 173 tool rows that match a real meteor, 152 were called meteor, 21 uncertain and none "not a meteor". Both known false rows there were called "not a meteor". Inside the clean window the reference list decides; elsewhere the helpers' verdict decides.

| part of the run | not a meteor | meteor | uncertain | kept |
|---|---|---|---|---|
| 11 Dec evening | 46 | 14 | 9 | 23 |
| 12 Dec 21:58–22:08 (light painting: people, torches, lit ground) | 430 | 3 | 11 | 14 |
| 12 Dec, other test sessions | 94 | 8 | 1 | 9 |
| 13 Dec before 05:20 | 30 | 185 | 2 | 187 |
| 13 Dec 05:20–07:34 (satellites, then dawn) | 65 | 175 | 19 | 194 |
| 15 Dec 00:34–07:19 | 69 | 216 | 42 | 258 |
| **all** | **734** | **601** | **84** | **685 rows in 605 frames** |

Most "not a meteor" rows after 05:20 are satellites whose trail continues in a side tile. Most "uncertain" rows are streaks cut by the picture edge, where the side tiles cannot show a continuation.

### Speed (same PC, 12 workers, ORF files on an internal disk)

| step | time |
|---|---|
| frame pass, 6531 previews | about 22 min |
| pixel tests, 2153 | about 8 min |

## 9. Star motion from more pairs (version 1.2, 2026-12-23)

**The fault.** Every frame is compared with the brightest value of the frames before and after within $\pm d$ px, $d=\lceil v\,(\Delta t+t_\text{exp})\rceil+1$, so that the moving stars cancel ($v$ = star motion in px/s, one value for a session). Version 1.1 measured $v$ on three pairs of a session: the first, the middle and the last. In the session of 15 December (3005 frames) the first pair had light on the scene and the last pair was in twilight. The result was $v=0.347$ px/s in place of $0.105$, $d=6$ in place of $3$ px, and short faint meteors next to stars were hidden.

**The change.** Up to 15 pairs, spread evenly inside the session; the session takes their median. Measured on 306 pairs of all sessions of the same photo folder: seven sessions change ($d$: 6→3, 6→5, 5→2, 4→5, 6→5, 4→3, 118→3 px), all others keep $d$. In a pair, tiles that move more than 4 × the median + 2 px are left out: the sky moves as one piece, and a black foreground gives chance matches of 30–150 px. Checked on 271 pairs of 78 sessions: besides sessions of 2–10 frames (for example 2.50 → 0.26 px/s) only one session changes (5 → 4 px). Control on 190 frames of that session (Canon R6, 2026-12-12 21:50–22:22): 5 of 5 confirmed meteors stay, 42 candidates before and after, and no false trail from a star; two of the new ones are faint trails in one frame only.

**Test on the same night, the session of 3005 frames, RAW previews.**

| | version 1.1 | version 1.2 |
|---|---|---|
| candidates before 06:00 | 152 | 181 |
| of the 137 meteors confirmed by eye before 06:00, found | 137 (by definition) | 136 |
| candidates that the other version does not have | 7 | 38 |

All 38 new candidates were looked at: 34 show a trail in one frame only, 2 go on in a neighbour frame (satellites), and at 2 places nothing is to be seen. After 06:00, before dawn, satellites are in sunlight again. There version 1.2 has 100 new candidates and drops 23 that were confirmed by eye; for 19 of these 23 it now sees a continuation in the next or the previous frame, so most of them are probably satellites. The candidates of these hours need the check by eye most.
