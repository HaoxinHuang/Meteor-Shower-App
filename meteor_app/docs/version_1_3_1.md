# Version 1.3.1: long meteors to their real ends, zoom in the check by eye

Two changes (27 Dec 2026). They came from the question of a user whose meteor was longer than the picture of stage 4.

```text
Stage 4  Check by eye
        └─ the three pictures can be cut wider or narrower, up to the whole photo        [NEW]
        ▼
Stage 5  Measure: fit the line to the piece the search found, find the ends of its light
        │
        ├─ the light ends within 40 px of the piece → as before
        └─ the light reaches that limit → follow it                                      [NEW]
                ├─ look ahead as far as the trail is long (120 to 800 px)
                ├─ light goes on → move the end, fit the line again on the longer trail, look again
                └─ dark place, or edge of the photo → this is the end
        ▼
Two marked pieces of one trail → one meteor                                              [NEW]
        ▼
Cut the meteor out, sort (as before)
        ▼
Stage 6  Place on the base picture
        ├─ the stars prove the place of the whole meteor → place it
        └─ its far end lies over the ground or outside the picture → place the longest part that is proven   [NEW]
```

## 1. Ends of a meteor

**What was wrong.** The search often finds only a piece of a long trail. Stage 5 looked for the ends of the light at most 40 px beyond this piece (`compose_job._measure_frame`). So a long meteor was cut short in the layer.

**The rule.** Let $s$ be the position along the trail and $t$ the distance across it, both in RAW pixels. $I(s)$ is the light on the line ($|t|<2.5$), averaged over 24 px along it. $\sigma$ is the scatter of the same average beside the line, at $t=\pm11$ and $\pm16$. The trail goes on as long as

$$I(s) > 3\,\sigma .$$

This is the test that was used before; only the limit of 40 px is gone (*numerical rule, unchanged*). Stars do not count, because $I$ comes from a running median over 21 px along the trail.

**Why the line is fitted again.** A meteor moves on a great circle of the sky. A piece of length $L$ gives the direction of the line with an error of about $\delta/L$, where $\delta$ is the error of its position across the trail. At a distance $D$ from the piece the line is then off by $\delta D/L$. With $D\le L$ in each round this error stays near $\delta$. Then the fit is made again on the longer trail (`refine_track`). If the light scatters by more than 1.5 px about the line, it is not one straight trail, and the round is not used.

**Guards.** A trail is not followed further when the box around it is larger than 9 million pixels. The memory of the later steps grows with this box. Cut-outs above 4 million pixels are made in tiles, with the same pixels.

**Old results.** Frames measured before version 1.3.1 are measured again with the next press of the button (`ENDS_RULE`). The page says so.

**Ground and picture edge.** Longer meteors reach places of the base picture without stars more often. There the star fit cannot prove the position (`meteorstate.trail_state`). The program then takes the longest part of the meteor that the stars prove, and lets the light end there over 20 px. In a real photo the meteor would go behind the mountain in the same way. This is tried only when the piece from the search has a proven place, so no meteor is placed that was refused before for its stars.

### Tests

*Trails of known length*, added in memory to 11 real RAW photos of five camera folders. The program got only a piece from the middle (*measured*):

| Trail | True length | Found before (median) | Found now (median) | Range now |
|---|---|---|---|---|
| even light, S/N 6 per sample | 700 px | 163 px | 716 px | 711–724 |
| even light, S/N 6 | 1800 px | 295 px | 1817 px | 1809–1826 |
| even light, S/N 10 | 3200 px | 463 px | 3219 px | 3214–3222 |
| fading ends, S/N 10 | 1500 px | 259 px | 1369 px | 1281–1458 |
| faint, S/N 2.5 | 1200 px | 223 px | 1201 px | 361–1218 |
| short, S/N 8 | 110 px | 130 px | 130 px | 127–152 |
| short, bright star 14 px beyond the end | 150 px | 191 px | 193 px | 189–257 |

The found length is about 16 px too long for a bright trail, before and now: the averaging over 24 px reaches past its end. A faint trail can still end too early where its light drops below the limit (3 of 11). A bright star right at the end can add up to about 50 px.

*Real meteors*, a copy of the Geminid run, 914 meteors (*measured*):

| | Result |
|---|---|
| Followed beyond the piece | 554 |
| Longer by more than 20 / 100 / 500 px | 413 / 100 / 4 |
| Not followed: same numbers and same pixels as the old code | all of the sample (31 of 31) |
| One trail that was counted as two meteors | 1 |
| Geminids | 555 (557 before: one joined pair, one meteor whose full path misses the radiant) |
| Placed on the panorama | 457; placed before and not now: 1 |
| Time | measuring 848 photos 5.1 min (at low priority, other work on the PC), layer 90 s |

By eye about 40 followed meteors were checked on the RAW photos: the added parts are light of the trail.

*Not tested:* a real meteor longer than 1531 px; a made-up trail of 4100 px ran through all steps with 2.4 GB of memory.

## 2. Zoom in the check by eye

Buttons −, + and 100 % below the picture, keys O (out), I (in), Z (100 %), Ctrl + wheel, two fingers on a trackpad. Each step halves or doubles the width of the cut-out; the last step out shows the whole photo. The app cuts the same three photos again (`strips.render_zoomed`), with the same stretch and the same marks. Nothing is written to a file, and the normal pictures are the same bytes as before. A new candidate opens at 100 %. *Not tested on a Mac.*

## 3. Tests of the app and of the packages

| Test | Result |
|---|---|
| Self-test of the whole app (`selftest.py`) | 46 checks passed |
| Packed Windows app against the source, every function, 92 photos | 92 result files compared, 0 differences; the exported TIFF files are equal in every pixel |
| Zoom in the packed Windows app | 39 pictures of 6 candidates, all right |
| Hint for old measurements in stage 5 | shown for a run of version 1.3, not for a new one; English, Chinese, Japanese |
| Mac package, checked on Windows (`test_mac.py`, `sim_mac.py`) | 36 of 36 and 34 of 34 checks passed |
| Mac package on a real Mac | *not tested* |
