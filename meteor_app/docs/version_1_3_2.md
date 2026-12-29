# Version 1.3.2: stitched arch panoramas, faint tails, meteors seen by two cameras, and mouse wheel and dragging in the check by eye

28 Dec 2026. Changed since version 1.3.1: `basemap.py`, `meteorstate.py`, `compose_job.py`, `app.py`, `strips.py`, `web/review.html`, `web/lang.js`.

Part A: placement on stitched arch panoramas. Part B: faint tails. Part C: one meteor seen by two cameras. Part D: mouse wheel and dragging in the check by eye.

# Part A: stitched arch panoramas

```text
Stage 6  Solve the base picture tile by tile (as before)
        ▼
Find the projection of the whole picture from the solved tiles                         [NEW]
        ├─ solved tiles lie within 0.25 deg of it (median) → keep it
        └─ else → no projection; everything below works as in 1.3.1
        ▼
Place each meteor with the tile map and the stars beside it (as before)
        │
        ├─ placed, no projection found → keep it, as before
        │
        ├─ placed, projection found → place it by the projection too                   [NEW]
        │       └─ keep the one whose weakest part is better, the first one if equal
        │
        └─ refused → place it by the projection and the stars beside it                [NEW]
                ├─ the stars prove it → placed
                ├─ it crosses the left/right edge of a 360 deg picture → its longer part
                └─ not proven → refused, as before
```

## What was wrong

A stitched panorama has seams. At a seam the picture jumps, and the stars jump with it. In the arch picture of the test the jump is about 5 to 8 px (*measured*). The app fits one smooth map per tile (1408 px). A tile with a seam fits neither side and stays unsolved, and its neighbours continue it wrongly. A meteor near the seam was then refused ("0 matched stars"), although its place can be proven from the stars.

## The method

**1. One projection for the whole picture.** PTGui draws the whole panorama with one projection. For the round kinds, with $\theta$ the angle from the axis, $f$ the focal length in px and $k$ the fisheye factor,

$$R=\frac fk\tan k\theta\ (k>0),\qquad R=f\theta\ (k=0),\qquad R=\frac fk\sin k\theta\ (k<0).$$

$k=1/2$ is stereographic: $R=2f\tan(\theta/2)$. The kinds tried are round, cylinder (with equirectangular), Mercator and Panini, the last three also on their side. The numbers of the projection come from a robust least-squares fit to the solved tiles (`find_projection`, about 1.2 s once per base picture).

**2. The stars beside the meteor.** The projection $\mathbf q(\mathbf v)$ of a sky direction $\mathbf v$ is right to some px only, because of stitching errors and refraction. The rest is measured at points $\mathbf c_j$ along the meteor, about 120 px apart, each from the stars within 320 px:

$$\mathbf p=\mathbf q+\sum_j w_j(s)\,\big[\mathbf a_j+A_j(\mathbf q-\mathbf c_j)\big].$$

$s$ is the position along the meteor and $w_j$ are cubic B-spline weights. This is the idea of "as-projective-as-possible" stitching: one global map, and a local correction that changes smoothly (`guided_fit`, up to 0.04 s per meteor).

**3. The proof is the old one.** A meteor is placed only if enough list stars are found, far more than by chance, and near every part of it. Nothing is forced.

**4. Which of the two.** If both ways are proven, `weakest` decides. It takes the share of list stars found within 200 px of each point of the meteor, and of these shares the smallest. A fit that holds on one side of a seam only has a value near 0 at its other end; a right one has about 0.9 everywhere. The placement with the larger value is kept. There is no limit to tune in this rule. *(A first version had two limits. It kept a tile placement 2.3 px off although the other way was right within 0.2 px, so the limits were taken out.)*

## Tests

Clean artificial arches, 39 meteors placed (before: 23), largest error 1.14 px. With seams, 27 placed (before: 12), 3 of them more than 1.5 px off, up to 6.5 px; these three cross a step of 8 to 13 px. The Geminid panorama drawn as an arch: 299 meteors placed (before: 231), 9 above 1.5 px (before: 27), all of them near holes of that test picture.

**Normal panoramas do not change.** The Geminid run was placed with the old and the new files: 456 of 456 placed meteors have the same numbers, and all 961 million stored light values are the same bit by bit. That panorama follows none of the known projections (43 px off), so the new way stays off there.

## Limits

- A meteor that crosses a seam: the picture itself jumps there. A smooth trail cannot be right on both sides.
- The new way needs a picture with one of the projections above. A panorama of another kind is placed by the tiles only.
- The photo side still has no star fit of its own. The error of the lens model goes into the place: about 0.5 px in the test photo beside the meteor, 7 to 10 px at the far right edge of that photo (measured on the arch, 15000 px wide).

# Part B: faint tails

```text
Stage 5  Measure: line fitted, visible ends found, long trails followed (as in 1.3.1)
        ▼
Look beyond each end for a faint tail                                                  [NEW]
        ├─ light on the line in windows of 40, 80 and 120 px
        ├─ compare with the same windows on 24 lines beside it
        ├─ above 3.5 x their scatter → the tail goes on
        ├─ at last: whole tail brighter than the lines beside it, and at least 40 px long?
        └─ none → the end stays, everything as before
        ▼
Cut the meteor out, with its tails; note where the bright part ends                    [CHANGED]
        ▼
Stage 6  Noise removal along the trail
        ├─ bright part → as before
        └─ tail → longer smoothing (12 instead of 3 px) and a lower gate                [NEW]
```

**What was wrong.** A meteor often fades slowly. The end was set where the light, averaged over 24 px, falls below $3\sigma$. A tail is weaker than that over a long way. In the test photo of 28 Dec 127 px of 1189 px were missing.

**Finding the tail.** The scatter of an average falls with the length $W$ of the averaged piece, about as $\sigma_W\propto 1/\sqrt W$. So a longer window can prove weaker light. The scatter is measured, not calculated: 24 lines parallel to the meteor, 10 to 65 px beside it, go through the same steps. They hold the same noise and the same stars, but no meteor. The tail goes on while one window ($W$ = 40, 80 or 120 px, median of the light) is above $3.5\,\sigma_W$.

**Its end.** With $I(x)$ the light at the distance $x$ beyond the old end and $\bar I$ the median light of the tail, the end is the $x$ that makes

$$\sum_{x'\le x}\Big(I(x')-\tfrac12\bar I\Big)$$

largest. This is the best split into "light before, dark after". A tail is searched at most 300 px far, and not farther than the meteor is long.

**Two last conditions.** The whole tail must be brighter than the 24 lines at the same place, again by 3.5 times their scatter. A diffuse patch of light is not. And it must be at least 40 px long, the length of the shortest window. A shorter one is not proven.

**Noise removal.** Before, light was multiplied by $Y^2/(Y^2+q^2)$ with $q=1.3\,\sigma$. A tail lies near $q$ and mostly vanished. In a proven tail the smoothing along the trail grows from 3 to 12 px, and $q$ falls with the noise, by $\sqrt{3/12}$.

**What stays.** The width of the glow and the brightness per degree of a meteor come from its bright part (`bright` in the cut file and in `measure.json`). So a tail changes neither the glow nor the brightness filter. The signal to noise that the uniform brightness uses is the one of the bright part. A meteor whose tail reaches ground or the picture's edge is placed with its longest proven part (rule of 1.3.1). Frames measured before are measured again (`ENDS_RULE = 2`).

## Tests of part B (measured)

The rule was chosen on 145 photos of the Geminid run (every sixth of 848). Two more sets of 141 photos showed that the two last conditions were needed. The numbers below are from a fourth set of 142 photos that no choice was based on.

| Test | Result |
|---|---|
| Real ends that get longer | 10 of 286 (3.5 %), by 43 to 300 px, median 120 px |
| False tails: the same step on lines 100 and 170 px beside every meteor | 2 of 1062 (0.19 %) |
| Added even tail, 3 σ over 24 px, 100 px long | found 65 %; end of the found ones at 101 px (median) |
| Added even tail, 3 σ, 200 px long | found 85 %; end at 197 px |
| Added tail that fades from 4 σ to 0 over 150 px | found 59 %; end at 82 px |
| Meteors without a tail, with and without the step | 38 of 38 identical |
| Time per photo | 4.1 s, before 3.8 s |

The test photo of 28 Dec: 127 px found at the start, 0 px at the other end, 1189 px in all. In the photo moved by matched stars only (part A) the light of the tail is 13 times above the scatter, and it lies within 0.3 px of the placed path.

Old and new program, the same photos:

| What | Result |
|---|---|
| Finished Geminid run (measured before), stage 6 again | 456 of 456 meteors identical, all 961 million light values |
| 223 photos from the RAW files to the layer: measured meteors | 232 in both; 21 have a tail now (median +114 px) |
| Meteors without a tail | all measured numbers identical, 211 of 211; all numbers of the layer identical, 128 of 128 |
| Meteors placed | 138 → 139; none lost. The new one has a star fit of 1.3 px rms, the weak end of what the program accepts (median 0.39 px) |
| Shower of each meteor | none changed |
| Brightness per degree for the filter | with a tail at most 0.5 % different, without a tail identical. With the tails counted it would fall by 13 % (median) and up to 35 % |
| Reference brightness of the layer | +1 %, because of the one meteor more |

`python selftest.py`: all 46 checks passed.

## Limits of part B

- A tail weaker than about $3.5\,\sigma_W$ over 120 px is not found. A fading tail is found up to about half of its length.
- A false tail is possible, when stars or noise lie on the line: 0.2 % of the ends (measured), about one in twenty of the added tails (estimated).
- With the stretch at 1 a tail stays hard to see, because the sky of the base picture is much brighter than it. The slider "Stretch" lifts it. For the test photo, stretch 0.6 with brightness 1.8 gave the same contrast as in the RAW photo.

# Part C: one meteor seen by two cameras

```text
Stage 5b  Sort: clock offsets between the cameras (as before)
        ▼
Two views at the same time (both exposures + 60 s)?
        ├─ great circles within 1°, arcs overlap → one meteor (as before)
        ├─ shorter trail within 0.2° of the longer one's circle,
        │  and at least half of it beside the longer one → one meteor      [NEW]
        └─ else → two meteors
```

**What was wrong.** With $\varepsilon$ the error of a trail's ends and $\ell$ its length, the direction of the trail has the error $\delta\approx\sqrt2\,\varepsilon/\ell$. For a trail of 2° this reaches 2°, more than the limit of 1°. So one meteor was sometimes counted as two and shown twice, one view on top of the other. The distance beside the longer trail has only the error $\varepsilon$.

**The clock offsets** still use the old rule alone, so they do not change. Setting: `--dup-side` (0.2°).

## Tests of part C (measured)

| Test | Old rule | New rule |
|---|---|---|
| Geminid run, measured 28 Dec: meteors seen by two or more cameras | 59 | 67 |
| The same run, measured 23 Dec | 62 | 67 |
| Pairs that were joined and are separate now | – | 0 in both |
| Shown twice on the panorama | 4 | 0 |
| Everything else in the sorted list, clock offsets | – | identical |
| Artificial meteor seen twice, ends moved by 0.02° / 0.05° / 0.1° | 85 / 52 / 30 % joined | 100 / 99 / 77 % joined |
| Two different artificial Geminids at the same moment | 0.067 % joined | 0.075 % joined |

In the real pairs the distance is at most 0.11° and the times agree within 9 s. At wrong times (3 to 60 minutes apart) the new condition alone would join about 0.02 pairs in the whole run (expected number).

**Limit.** Cameras that stand far apart see a meteor at different places (parallax: 1 km at 100 km distance is 0.6°). For them the new condition does not help, and the old rule decides as before.

# Part D: mouse wheel and dragging in the check by eye

```text
Turn the wheel over the three pictures, or drag them
        ├─ wheel → one step per notch, factor 2; the place under the mouse stays     [NEW]
        └─ drag  → all three pictures move together with the mouse                   [NEW]
        ▼
The page moves and stretches the picture it has, at once                             [NEW]
        ▼
The app cuts the same three photos again, at the new place and width                 [CHANGED]
        ▼
The exact picture takes the place of the moved one
```

**The place under the mouse.** Let $h$ be the half width of the cut-out, $x_0$ its left edge, both in px of the reduced photo, and $u$ the position of the mouse in one picture, from 0 to 1. The place under the mouse is $p=x_0+2hu$. For the new half width $h'$ the left edge is $x_0'=p-2h'u$, and the same for the rows. While the mouse does not move, the page keeps $p$. So turning out and in again ends at the picture where it began, also at the edge of a photo.

**Limits of the shift.** The cut-out stays inside the photo. A cut-out wider than the photo has the photo in its middle, as before.

**Mouse or trackpad.** A mouse sends equal pieces, one per notch: each is one step. A trackpad sends many small, unequal pieces, and more after the fingers have left. There the first step comes at once, further ones after every 100 px, at most five per second, and none while the movement dies away. Ctrl + wheel, two fingers, the buttons and the keys O, I work as before.

**What stays.** Beside and below the pictures the wheel moves the page. Every candidate opens in its normal picture at 100 %; Z or the button 100 % brings it back. Without a shift the page asks for the same pictures as before. Nothing is written to a file. The request has two new values, `x` and `y`: the photo px in the middle of the cut-out. An app started before this change does not know them; the page then leaves out the dragging.

**Labels above the pictures.** The three pictures together are at most 1400 px wide, but their labels had no such limit, also in earlier versions. In a window wider than about 1770 px the labels moved away from their pictures. Now both have the same limit. Nothing else changes.

## Tests of part D (measured)

| Test | Result |
|---|---|
| Cut-outs without a shift, old and new program, 1997 candidates at every zoom step | 13756 of 13756 the same |
| Pictures without a shift, 41 candidates of all camera models, every step | 322 of 322 the same, byte by byte |
| Time for one picture | median 25 ms; the moved picture shows after 2 ms |
| Page in Chrome and in WebKit (the engine of the Mac app): wheel, Ctrl + wheel, drag, drag then zoom, zoom then drag, next candidate, edge of the photo, no frame before or after, 5 camera models, small and large window, whole frame open | all passed |
| Place under the mouse after a wheel step | the same within 0.01 px, before rounding to whole px |
| Exact picture against the moved one | at most 1 px of the screen apart |
| Real Windows wheel messages, in Chrome and in the app's own window | one notch, one step |
| 3000 artificial trackpad swipes with a dying movement | 97 % make 1 or 2 steps, at most 6; none later than 0.6 s after the fingers left |
| Marks M, N, U and comments right after wheel and drag | all in the files |
| Page in English, Chinese, Japanese | complete |
| Middle of each label against the middle of its picture, windows 900 to 2560 px wide, the three languages | at most 0.7 px apart; before, up to 662 px in the widest window |
| By hand on the screen, in the app's own window, small and full size: wheel notch by notch from 25 % to 1600 %, drag in the left and in the middle picture, button let go outside the window, drag past the photo's corner, wheel over the list, key Z, mark after a drag | all right; mouse moved by (104, 69) px, the star by (105, 69) px |
| Many notches that arrive as one single message | one step |
| Real trackpad, real Mac | *not tested* |

# Tests of version 1.3.2 and of its packages (measured, 28 Dec 2026)

| Test | Result |
|---|---|
| Self-test of the whole app (`selftest.py`) | 46 of 46 checks passed |
| Packed Windows app against the source, every function, 92 photos | 92 result files compared, 0 differences; the exported TIFF files are equal in every pixel |
| Part A in the packed Windows app: the test photo on the real arch, from the lens to the TIFF | placed by the projection, 275 stars, 0.28 px rms, 1220 px long; path and TIFF equal to those of the source |
| Part B in the packed Windows app | 1 of the 23 meteors of the 92 photos has a faint tail, same as in the source |
| Part C in the packed Windows app: a copy of the Geminid measurements sorted | 67 meteors seen by two or more cameras; the whole list equal to that of the source |
| Part D in the packed Windows app: zoom and shift | 53 pictures of 8 candidates, all readable; asked for by place or by step, the same bytes; a shift moves the picture by the right distance (agreement 0.97 to 1.00 in 7 of 7); wheel, drag and marks tried by hand |
| Mac package, checked on Windows (`test_mac.py`, `sim_mac.py`) | 36 of 36 and 34 of 34 checks passed; its scripts are those of the source |
| Mac package on a real Mac | *not tested* |
