# Version 1.2 (2026-12-23): faster, with the same results

The aim: less waiting, and the same meteors, places and pictures as version 1.1. (Two things are different on purpose, see section 4.) Every change below is an **exact rearrangement**: the same formulas on the same numbers, worked out in another order or not worked out twice. No approximation and no model was changed. Numbers marked *measured* come from tests on this PC (i7-14700F, 8 fast and 12 small cores, 64 GB).

```text
Scan: list the photos once, read each file's camera data once                         [CHANGED]
        ▼
Search, frame by frame: small strips, sorted cells, no copies                         [CHANGED]
        ▼
Test the streaks: only the band around each trail; every picture is read once         [CHANGED]
        │
        └─ results are kept in work\tests.jsonl and work\tiles.bin                    [NEW]
        ▼
Lenses: all cameras at the same time                                                  [CHANGED]
        ▼
Measure: star search in small blocks; the RAW reader gets its share of the cores      [CHANGED]
        ▼
Base picture: star search in worker processes                                         [CHANGED]
        ▼
Layer: the workers write their blocks themselves                                      [CHANGED]
        ▼
Live picture: follows the slider while it moves                                       [CHANGED]
        ▼
Export: made and packed in bands, by several threads                                  [CHANGED]
```

## 1. Times

The photos of the real Geminid nights, on this PC (*measured*). "1.2" is the finished version on a quiet PC. Three rows are older: the repeated search, the next candidate and the live picture were measured before the parts were joined, on a busy PC. The times of 1.1 come from the job logs of the real work or from test runs with version 1.1; other programs were running then, so the true factors are somewhat smaller.

| Stage | Data | 1.1 | 1.2 |
|---|---|---|---|
| Scan | 11,035 photos | 118 s | 55 s (15 s when the files were read shortly before) |
| Search | 1.1: 10,389 photos; 1.2: 11,035 | 55 min | 9 min |
| Search again after 105 new photos | tests and contact sheets only | 18 min | 13 s |
| Lenses | 8 cameras | 9.3 min | 1.0 min |
| Measure | 1.1: 791 frames; 1.2: 848 | 14.7 min | 4.8 min |
| Base picture | 20015 × 22218 px | 8.6–11 min | 23 s |
| Quick test, first time | 30 meteors | 49 s | 6 s |
| Layer, first time | 915 meteors, 456 placed | 52 s | 18 s |
| Export, black | 276 meteors | 18 s | 3 s |
| Export, transparent | 276 meteors | 26 s | 3 s |
| Next candidate on the review page | after the key | 0.15 s | 0.01 s |
| Live picture | while a slider moves | none | 5–8 pictures per second |

The page now expects 0.06 s per photo with 12 workers (`SEC_PER_FRAME`; measured: 0.049 s). More than 12 workers did not help on this PC: 12, 16, 19, 23 and 27 workers did 14.4, 14.1, 14.0, 13.2 and 13.2 frames per second.

## 2. Why the results are the same

| Step | What is done now | Why nothing changes | Code |
|---|---|---|---|
| Smoothing of a frame, 0.7 px | strips of 8 rows that fit into the fast memory of the processor | same weights, same order of the sums, double precision, rounded at the same places | `fastframes.smooth_lum` |
| Level and noise of the sky in cells of 32 × 32 px | each cell is sorted once; the median and the median distance from it are both read from the sorted values | a median does not depend on how it is found | `fastframes._median_mad` |
| Brightest neighbour value within $d$ px | the picture is compared with itself, moved by 1, 2, 4 … px, until the window $2d+1$ is reached | a maximum does not depend on the order | `fastframes._widest` |
| Groups of bright pixels | built from runs along the rows; groups that are too small are left out before the exact formula | strict limit, see below | `fastframes._groups` |
| Joining of streaks, "seen before" test | only pairs that can fit are compared | the conditions are the same, the skipped pairs fail one of them | `fasttests.join`, `label_geometry` |
| Pixel tests of a trail | only the band around the trail is cut out, smoothed and resized | the weights beyond the band are zero | `fasttests.run_pixel_tests` |
| Star search on RAW frames and on the base picture | the same detector, block by block | the blocks end on the borders of the detector's cells | `skygeom._detect`, `starfind.py` |
| Lens fit, blind solve | the trial lenses are divided among processes; the best is chosen by the old rule | the order of the trials is kept | `compose_job.find_lenses` |
| Tile map of the base picture | written out for whole arrays; predictions are kept, not repeated | same formulas | `basemap.py` |
| Export | bands of the picture are packed by several threads and written in order | the same strips, the same packing: the file is the same byte for byte | `layerview.export` |

**The limit for small groups.** The finder takes a streak only when its length $\ell=\sqrt{12\,v}$ is at least 12.5 px ($v$ = the larger variance of the pixel places, px²). For a group in a box with the diagonal $D$ (px) the variance is at most $D^2/2$. So $\ell\le\sqrt6\,D$, and a group with $D\le 5.1$ px can never be a streak. It is left out before $v$ is worked out.

**The fast cores.** Windows 11 takes a process without a window for background work and runs it on the small cores of a processor with two kinds of cores, while the fast ones have nothing to do. Every process of the app now tells Windows that it is no background work (`workers.full_speed`). This changes no setting of the PC and ends with the process. In a test of the first step alone (smoothing), one process then did 14.0 pictures per second instead of 6.5 (*measured*). The search has the same priority as other programs, as in version 1.1. The price: while a search runs, other heavy programs are slower than with version 1.1.

**The memory.** The number of workers now also depends on the free memory. One worker of the search needs 0.2–0.5 GB (before up to 0.9 GB), one of the measuring step up to 0.9 GB for 50 megapixels (before 1.8 GB), the export 0.5 GB (before 4.5 GB for the large panorama) (*measured*).

## 3. How it was tested

Version 1.1 was frozen, and every part was compared with it, number for number and file for file.

| What was compared | Data | Result |
|---|---|---|
| Search of every photo: sky rating, stars, all streaks with all digits | 10,388 frames of the real run | 0 different, 19,591 streaks |
| Star motion | 474 pairs of frames | equal |
| Pixel tests, tables, 168 contact sheets, 1954 review pictures | the real run, 2756 candidates | equal bit for bit, files equal byte for byte |
| Whole search, version 1.1 and the finished 1.2, both from zero | all 11,035 photos of `F:\Geminid` (369 sessions, 20,390 streaks, 2133 candidates) | all tables, 183 contact sheets and 2133 review pictures equal byte for byte (65.5 min and 8.9 min; other programs were running during the first) |
| Lenses | 8 cameras | all numbers equal |
| Measuring: every number, every cut-out | 106 + 60 frames; and 260 frames that version 1.1 had measured in the real work | equal |
| Base picture: star list, map, check picture | 5 pictures, up to 445 megapixels | equal |
| Sorting, base picture, quick test, layer, black and transparent TIFF, version 1.1 and the finished 1.2 | the real results: 915 meteors, the panorama of 445 megapixels, 456 meteors placed, 276 exported | all numbers equal, both TIFF files and all check pictures equal byte for byte |
| Live pictures | 132 pictures | the same files |
| Old results opened with 1.2, and results of 1.2 opened with 1.1 | copy of the real results | equal, no error |

Then six independent reviewers looked for cases in which 1.2 differs from 1.1 or fails. They ran about 100,000 random cases and many damaged files, stopped jobs and unusual pictures. Four more then checked the packed app, the repairs and all texts. The faults that were new in 1.2 are repaired, and each repair was tested with the case that had shown the fault. (Faults that version 1.1 has too are listed at the end.)

| Fault of the first 1.2 | Repair |
|---|---|
| Very wide star motion window (short exposures with long pauses): not enough memory, the frame counted as unreadable | windows over 256 px use the old function |
| Live picture on a large screen did not follow the sliders at some zooms | the page now asks for a smaller part of the picture, or for a less sharp copy |
| Export stopped half way: an older TIFF of the same name was lost | the file gets its name when it is complete |
| `work\tiles.bin` deleted by hand: the search stopped with an error | the picture is looked at before it is used, and made again if it is broken |
| Photos added after a stopped search: two review strips showed the old neighbour | strips are drawn again when a photo they show has changed |
| Lens search of a camera model that is not in the app's table, with two focal lengths: the sensor width of one was used for the other | the table is no longer changed during the search |
| Fast keys on the review page: a mark was sometimes not taken, or lost when the page was left at once | marks wait in a queue and are saved together; the page is left only when they are in the file |
| Other programs kept every core busy: the search almost stood still, because its processes had a lower priority | normal priority again, as in 1.1 |
| Photos taken out of the folder and put back later: a review strip could keep a wrong neighbour | the app notes which photos a strip shows |
| Export over a TIFF that is open in another program failed without a clear message | written into the open file if that program allows it, as in 1.1; if not, the app says so and keeps the finished layer |
| Base picture saved as 32-bit decimal numbers (float), with empty pixels (NaN) or a sky below zero: stars could be lost | these pixels are now treated as in 1.1 |

Three faults that version 1.1 has too are repaired as well. An export named `layer`, `select`, `measure`, `lenses` or `base` replaced a file of the app with the same name; such a name is now refused. And the worker processes stayed when only their job was ended from outside, for example in the Task Manager; now they end with it. And in the packed app a new glow size in stage 6b now and then ended with "used by another process": the worker processes of the app held the new file open themselves.

## 4. Two things that are different on purpose

1. **The numbers of the meteors (`ids`).** Measuring keeps the frames it already has. Until 1.1 these frames also kept the candidate numbers of an earlier search. Now they get today's numbers and marks. On a copy of the real results 580 of 915 meteors had old numbers; now all 915 agree with the review page. In an old results folder press "Measure the meteors", "Sort the meteors" and "Build the layer" once; no frame is measured again. Until the layer is built again, the list (.json) beside an exported layer still holds the old numbers.
2. **The live picture** changes while the slider moves, not only when it stops.

## 5. Good to know

- `work\tests.jsonl` and `work\tiles.bin` hold the results of the streak tests: about 215 MB for 10,000 photos. They may be deleted; the next search then makes the tests again.
- The saved states of the meteors (`compose\state`) are made once more at the first build after the update, because the code that makes them changed.
- `python selftest.py` runs the whole app on small artificial photos and writes a report.

## 6. Not tested

- On a Mac: the first start after a download in a browser (macOS then shows a warning), a search over thousands of photos, very large base pictures, and other Macs than the one in section 7.
- A PC with little memory or few cores: the rules were only checked by calculation and with a limited number of processors on this PC.
- Windows 10.
- Real photos of brands other than Canon, Nikon, Olympus and Sony, as before.

These faults of version 1.1 stay as they were:

- When two cameras have equally many meteors, the camera whose clock is the reference is chosen by chance.
- Photos that lie directly in the chosen folder, not in a subfolder, get their own file name as the name of their camera in stage 6c.
- A photo that is replaced by a changed one of the same name and size keeps its old search result. Use a new results folder in this case.
- A photo that is deleted while the search runs stops the search. Start it again: it goes on from there.
- Photos in very long paths (260 characters or more) are not found, and no message says so.
- A grey base picture with an opacity channel cannot be read: save it as RGB.
- When the live picture is moved completely off the screen, the text "error: empty region" appears. The picture is right.

## 7. Versions 1.2.1 to 1.2.4 (2026-12-24): first test on a Mac, and small repairs

The Mac: MacBook Air, Apple M1, 8 GB, macOS 26.6.2. The app came there through OneDrive, so macOS showed no warning. Numbers are *measured*.

| Test of version 1.2 on the Mac | Result |
|---|---|
| The app's own test | 51 of 51 checks (93 s); from the menu 47 of 47 (87 s) |
| Every function with 92 RAW photos (`package/test_package.py`) | all done; 316 s in the first run, 195 s in the second, when more memory was free and the search had 4 to 5 workers instead of 2 (this PC: 115-146 s). The longest step is the lens search, 155 s and 83 s |
| Memory in the same test, from macOS's own counters | at most 3.3 GB for all processes of the app together, at most 1.9 GB for one; 1.4 GB stayed free, no new swap |
| Same results as Windows? | the same 56 streaks and 28 meteors, 23 of 23 tracks, 11 of 23 meteors placed. Star errors differ by less than 0.001 px, sky directions by less than 6e-7 rad (0.1 arc second) |
| The finished 16-bit TIFF | 7743 of the 97,681 bright pixels differ, by at most 51 of 65,535 steps (0.08 %) |

The small differences are expected: another processor and other mathematical libraries round the last digits differently.

| Seen on the Mac | Windows too? | Now |
|---|---|---|
| Empty time fields (stage 3) show today's date in grey and look filled | no | an empty field looks empty until it is used |
| "Earlier searches" and stage 4 keep the old number of unchecked candidates after the review page | yes, when the review page is closed without "Home", or when a script sets the marks | the server counts every change of a mark, and the page reads its numbers again within 6 s (1.2.2; the way of 1.2.1, only when the window comes to the front, was not enough on the Mac); text that is being typed stays |
| Review page: the language list slips into a second row in a window of 1382 px | yes | one row from 960 px on; a long folder name is cut instead |
| Title "Meteor App", then "Meteor app" | yes | "Meteor App" everywhere |
| After an export the bar stays at 5120 / 5554 | yes | ends at 5554 / 5554. The last line was written only if the TIFF writer asked for one more strip, which it never does |
| The test report says 9 GB for a Mac with 8 GB | yes (69 for 64 GB) | counted in units of 2^30 bytes |
| The app's own test with real RAW files needs 3 GB in one process | yes (1.7 GB) | it reads them as the app does, one large picture at a time: 0.9 GB on Windows (1.2.2) |

**Memory of a worker on a Mac** (*measured*, six RAW files of 20 to 61 megapixels, one after the other in one process): 0.93 GB after the first (45.7 megapixels), 1.75 GB after the third, up to 2.45 GB with the one of 61 megapixels. On Windows the largest value for the same files is 0.97 GB. macOS keeps freed memory for the process; the public call `malloc_zone_pressure_relief` gave nothing back (tried, not used). The rule for the number of workers (`compose_job.raw_pool`) expects 1.0 GB for 45.7 megapixels, as on Windows. It was left as it is, because the test above had enough memory with it. On a Mac with 8 GB, close other large programs before a long job with files of 50 megapixels or more; this case was not tested.

No calculation was changed: the source version 1.2.1 and the packed Windows apps 1.2.1 and 1.2.2 give the same tables and the same TIFFs, pixel by pixel, as version 1.2.

Checked again on the Mac with 1.2.2: 51 of 51 checks of its own test (79 s, at most 2.2 GB in one process instead of 3.0 GB, no new swap); the counts are right within 10 s after the review window was closed with the red button, with the app in the background; the export button ends at 5554 / 5554; the empty time fields look empty and the header is one line (seen with 1.2.1). The installed 1.2.2 passed its own test too (51 of 51, 89 s). Typing and clearing a date works, and stages 1 to 6c and the review page are complete in Chinese and Japanese. Not checked on the Mac: the first start after a download in a browser.

**Version 1.2.3** repairs three small faults that the hand checks of 1.2.2 on the Mac showed:

| Seen on the Mac in 1.2.2 | Windows too? | Now |
|---|---|---|
| A date typed only in part (for example without seconds or AM/PM) looks empty when the field is left | no, but there too the search would silently have used all photos, because the browser gives no value for a half-typed date | the typed parts stay visible; "Start the search" says that the time range is not complete, and does not start |
| After a change of the language, the title bar of an open review window keeps the old language | yes | the page tells the program its new title (`/api/window/title`) |
| In Japanese, the name of stage 6b breaks before its last character in the menu | no | it breaks only between the two words |

Checks of 1.2.3:

- Windows: the packed app ran every function with the 92 photos; all tables and pictures and both TIFFs are the same as before, pixel by pixel. The app's own test: 45 of 45. The three titles and the message for a half-typed date were seen.
- Mac (the same MacBook Air): the app's own test 51 of 51 (85 s). Date field: a half-typed date stays visible, the message comes and no search starts, a complete date stays, a cleared field looks empty. The review window showed its title in Japanese, Chinese and English, and stage 6b breaks as "グローの / クイックテスト".
- Not tested on the Mac: a change of the language in the main window while the review window is open (on Windows the title follows), and the first start after a download in a browser.

**Version 1.2.4** is the first public version. The program is the same as 1.2.3. New: the licence (MIT) in `LICENSES.txt`, and the guides and the test report name the public page for problems and new versions.
