# Meteor app, steps 2 to 6: method, code and evidence

Status: built and tested, 2026-12-18 21:10; live meteor choice and the one-page layout added 2026-12-20. The app is now one page with a menu of the stages on the left (`http://127.0.0.1:8765/`; the old address `/compose` opens the same page). Its stages are numbered 1–4 (find, check, copy), 5 = steps 2, 4 and the sorting of step 5 here, 6a = step 3, 6b = a quick test of the glow on the brightest meteors (added later on 2026-12-20), 6c = the meteor filters of step 5 together with step 6: the meteors are chosen while the picture is watched. Restart `app.py` after an update. Command line: [compose_job.py](../compose_job.py).

## What the steps deliver

From the eye-checked meteors of a search (`runs/<name>`, verdict M or U), every chosen meteor is placed on the user's base picture at the position its own frame's stars give, and one 16-bit TIFF layer is written (same size as the base; black background for the Screen blend mode, or transparent for Normal or Screen). Placement uses the stars only: a meteor whose neighbourhood in the base does not show enough of the expected stars is left out, never forced in.

## Pipeline as built

```text
Eye-checked meteors (M, U) of runs/<name>
        ▼
Step 2  lenses       one lens per camera model + focal length, from its own stars
        │
        ├─ blind start: triangles of bright stars vs 173 typed named stars, trial lens families and focal lengths
        ├─ dense star list (refstars.py): 12 924 stars from 8 solved Olympus all-sky frames
        ├─ each frame alone: fit started from 13 focal lengths (±6 %), grown from the middle outward  [CHANGED 2026-12-21]
        ├─ joint fit on 6 frames: distortion shared, focal length and centre per frame                [CHANGED 2026-12-21]
        ├─ test: are the bright stars where the lens puts them?                                       [NEW 2026-12-21]
        │      ├─ fewer than 50 % found → lens refused
        │      └─ a lens kept from an earlier run is tested too; a wrong one is fitted again
        └─ up to three frames held out, from different folders  → compose/lenses.json
        ▼
Step 4  measure      per meteor frame (RAW, linear)
        │
        ├─ rotation K (sky → camera), focal length and centre from the frame's own stars              [CHANGED 2026-12-21]
        │      ├─ 45 % of the bright stars found → solved
        │      └─ fewer → starts from four-star patterns; still fewer → not solved                     [NEW 2026-12-21]
        ├─ brightness factor k of the frame from its stars
        ├─ finder's ends (preview) → RAW pixels; pieces of one streak joined
        ├─ line search, then block-wise track refinement (S/N > 5)
        └─ cut-out (signal, noise, sky track of 50 J2000 points) → compose/measure.json, compose/cuts/
        ▼
Step 5  select       Geminid test, length in degrees, duplicates across cameras
        │
        ├─ clock offset between every two cameras from meteors both saw  [CHANGED: ±3 h, chained]
        └─ duplicate groups (one meteor seen by two cameras)             → compose/select.json
           (the filters moved to step 6, page 6c: they act on the placed meteors while you watch)  [CHANGED 2026-12-20]
        ▼
Step 3  base         base picture → sky, tile by tile (basemap.py)
        │
        ├─ stars found at full size and on copies reduced 2× and 4× (soft stars)  [NEW]
        ├─ seed: blind start from four-star patterns [NEW], or two stars picked in a zoom window and named
        │      └─ local map at a picked star from trial matches, grown outward  [NEW 2026-12-20]
        ├─ tiles grown from the seed; each tile: pixel → sky polynomial, fitted to its stars
        ├─ second pass: unsolved tiles where the picture is magnified, tolerances × local scale ratio  [NEW]
        └─ each tile cell tested against the picture's bright stars (trusted or not) → compose/base.json
        ▼
Step 6  layer        build: every meteor marked M or U, all showers, every view of a duplicate  [CHANGED 2026-12-20]
        │
        ├─ saved state of this meteor valid? → read it, skip the next three lines              [NEW 2026-12-22]
        │      ├─ sky track → base pixels (tile map) → local fit to the base's stars around the meteor
        │      │      (stars missing near a point of the meteor, or not fully inside the picture → left out)
        │      ├─ cut-out ÷ k (one light unit for all cameras); colour smoothed along the trail; denoised trail
        │      └─ saved                                  → compose/state/<base>/<cut>.npz  [NEW 2026-12-22]
        ├─ approved double glow, split into trail, core glow and halo glow; sizes from the page
        ├─ pull warp into the base, × pixel-area ratio (light kept); camera position exact on every 8th
        │      pixel, cubic spline between, tested                                           [CHANGED 2026-12-22]
        └─ each meteor's three parts kept on its own, at full size and reduced 2×, 4×, …  [NEW]
               glow size law and p_ref from all placed meteors (fixed for the build)        [CHANGED]
               p_ref = 0.5 × median trail peak: the same for every glow size               [CHANGED 16:45]
                                     → compose/layer_<id>_blocks_L<L>.f16, layer.json; the base reduced
                                       2×, 4×, … once per base picture → compose/viewbase_<key>_L<L>.npy  [CHANGED]
        ▼
Page 6b quick test   the N brightest meteors of 6c's filter only (N = 30), glow sizes from the page  [NEW]
        │
        ├─ ranked by light per degree λ; tried brightest first until N are placed
        ├─ placed and stored exactly as in the build above        → compose/quick/layer_<id>_*.f16, layer.json
        ├─ glow size law and p_ref taken from the full layer, so the test looks as the full layer will
        │      └─ no full layer of this base yet → p_ref estimated from the test meteors (approximate)
        ├─ strengths, brightness, stretch shared with 6c and shown at once; ◀ ▶ centre each test meteor
        └─ glow size moved → the same meteors, only the glow is made again, by a helper process
               that keeps its workers running                    (/api/compose/glow, glowserver)  [NEW 2026-12-22]
        ▼
Page 6c live view    any change of filter, strength, brightness or stretch, no new build  [NEW]
        │
        ├─ filters: shower, length, brightness, cameras, nights, edge; then one per duplicate
        │      group, the longest view among the placed ones                (compose_job.pick, among=)
        ├─ sum of the chosen meteors' parts for what is on screen: overview (coarsest level)
        │      or a detail at the level the zoom needs                      (layerview.LayerView.region)
        └─ display mapping, Screen blend with the base                      (/api/compose/view)
        ▼
Export  16-bit TIFF, the meteors shown: out = gain · ½ · ((w_T T + w_C C + w_H H) / p_ref)^γ
        ├─ background black → RGB = out
        └─ background transparent → the same RGB, plus opacity α = max(out_R, out_G, out_B)
        and a list of the meteors used        → compose/<name>.tif, .json (name typed on the page, or
                                                 meteor_layer_<n>meteors_* from the settings)
```

Step 5 runs before step 3 in the code because it needs only the sky tracks; the page keeps the brief's order of sections.

## Symbols

| Symbol | Meaning | Units | Frame | Code |
|---|---|---|---|---|
| $\mathbf p=(x,y)$ | pixel position, x right, y down | px | picture (RAW or base) | `p`, `P` |
| $\mathbf d$ | unit direction | – | camera: X right, Y down, Z along the optical axis | `d` |
| $\mathbf v$ | unit direction | – | sky, J2000 equatorial | `v`, `sky` |
| $K$ | rotation sky → camera of one frame: $\mathbf d = K\mathbf v$ | – | – | `K` |
| $f, c_x, c_y, k_{1..3}, p_{1,2}$ | lens: focal length, centre, radial and decentring terms | px, px, – | RAW picture | `skygeom.Lens.p` |
| $L_\star$ | reference brightness of a list star: flux / (exposure · ISO · transparency) | ref. units | – | `refstars.npz: L` |
| $k$ | frame brightness factor, RAW units per reference unit per second | – | frame | `phot_k` |
| $E$ | meteor light in reference units, $E = M/k$ | ref. units · s | – | `light_ref` |
| $\mathbf u$ | tile pixel coordinates, $\mathbf u = (\mathbf p-\mathbf p_c)/S$ | – | base tile | `u` |
| $\mathbf g$ | stereographic plane coordinates of $\mathbf v$ about the tile's direction $\mathbf c$ | – | sky | `g` |
| $C$ | tile polynomial coefficients, $\mathbf g = C^{T}\,\mathrm{terms}(\mathbf u)$, degree 1–3 | – | – | `Tile.C` |
| $\mathbf a, A$ | local correction at a meteor, $\mathbf p_{\rm base} = \mathbf q + \mathbf a + A(\mathbf q-\mathbf q_0)$ | px, – | base | `LocalFit` |
| $\rho$ | base px per source px along the meteor | – | – | `scale_base_per_source` |
| $\lambda$ | meteor light per degree of trail | ref. units / deg | – | `lam_deg` |
| $p_{\rm ref}$ | brightness scale of the display: 0.5 × the median over the placed meteors of the trail's peak (99th percentile of the trail's luminance over its pixels above 1/1000 of its maximum); builds before 2026-12-20 16:45: the median of the peak of trail + glows over each meteor's box | ref. units / px | base | `p_ref`, `P_REF_KAPPA` |
| gain, $\gamma$ | page sliders: brightness and stretch exponent | – | – | `--gain`, `--gamma` |
| $T_m, C_m, H_m$ | meteor $m$'s three parts: trail, core glow, halo glow, kept on their own | ref. units / px | base | `layer_<id>_blocks_L<L>.f16`, index `layer.json: meteors[i].view` |
| $L$ | level of a stored copy: one stored pixel = the mean of $L\times L$ base pixels ($L = 1, 2, 4, \dots, F$, base width $/F \le 3000$) | – | base grid | `layerview.levels_for` |
| $w_T, w_C, w_H$ | page strengths of the three parts (1 = approved look) | – | – | `--trail`, `--core`, `--halo` |
| $\sigma_c, a_h$ | core and halo sizes of the median meteor; page factors on them | base px | base | `--core-size`, `--halo-size` |
| $w$ | complex stereographic coordinate about a picked star, $w = 2(\mathbf v\cdot\mathbf e_1 + i\,\mathbf v\cdot\mathbf e_2)/(1+\mathbf v\cdot\mathbf c)$ | rad | sky | `patterns._stereo` |
| $m$ | local similarity at a picked star, $z - z_1 = m\,w$ ($z = x + iy$) | px / rad | base | `click_start` |

## Step by step: equation → code

### Step 2: lens of every camera

Lens families, with $\theta$ the angle from the optical axis and $r$ the distance from the centre:

$$r = f\,g(\theta)\,\bigl(1 + k_1 w + k_2 w^2 + k_3 w^3\bigr),\qquad w = (g/2)^2,\qquad g(\theta) \in \{2\sin\tfrac\theta2,\ \tan\theta,\ \theta,\ 2\tan\tfrac\theta2\}$$

for equisolid (fisheye), rectilinear, equidistant and stereographic lenses, plus decentring terms. For the equisolid family this is the same formula as Part A's `camera.Camera` (difference $1.3\times10^{-15}$ in the unprojected direction). A blind star solve over trial lenses names the family, a rough focal length and the direction of each frame. Code: `skygeom.Lens`, `skygeom.blind`, `compose_job.lenses`.

**What was wrong until 2026-12-21.** The blind solve only needs the focal length within a few per cent. The fit that followed started 2–4 % too short for three cameras (Canon R6, Sony A7C II, Nikon Z 7 II) and settled on accidental star pairs. Its residual looked good (1.1–1.3 px), because only pairs closer than the search radius enter it. A small residual therefore says nothing about whether the lens is right.

**Test of a solution** (`skygeom.proof`). Take the $N = 400$ brightest list stars that the solution puts inside the picture, at $\mathbf q_n$, and the detected stars $\mathbf P_i$:

$$s_{\rm sky} = \frac1N \sum_{n=1}^{N} \bigl[\min_i|\mathbf q_n - \mathbf P_i| < 4\ {\rm px}\bigr]$$

$s_{\rm pic}$ is the same share the other way round: of the 200 brightest detected stars, how many have a list star within 4 px. Cloud and ground lower $s_{\rm sky}$; lamps and hot pixels lower $s_{\rm pic}$; so the larger one decides. The chance level is the share after moving the prediction by 60 px (1–3 %). A frame needs 0.45 and 5 times chance; a lens needs 0.5 above chance (median over its frames). On 813 solved frames of 8 cameras, right solutions gave 0.54–0.99 and wrong ones 0.02–0.37.

**Lens of one frame** (`skygeom.find_lens`). The fit is started from 13 focal lengths within ±6 % of the blind one. It uses the stars within 0.35 of the half diagonal first, where every lens of a family follows $r = f g(\theta)$, and then takes in wider zones and the distortion terms. The start with the largest share of stars found wins.

**Joint fit** (`skygeom.fit_group`). For star $n$ in frame $j$, with soft-L1 loss $\varrho$:

$$\min_{\{k, p\},\,\{f_j, \mathbf c_j, K_j\}}\ \sum_j \sum_n \varrho\bigl(\lvert \mathbf P_{nj} - \Pi(K_j \mathbf v_n;\ f_j, \mathbf c_j, k_{1..3}, p_{1,2})\rvert^2\bigr)$$

The distortion $k, p$ belongs to the glass and is shared. The focal length $f_j$ changes a little with zoom, focus and temperature (A7C II: 2830 px on some nights, 2841 px on others, 14 px at the picture's edge), and the sensor stabiliser moves the centre $\mathbf c_j$, so each frame has its own.

### Step 4: meteors from the RAW files

Frame pointing $K$, focal length and centre from the frame's own stars (`skygeom.solve_frame`), with the group's distortion. Weak ties hold the focal length (0.3 %) and centre (8 px) near the group's values; they matter only in frames with few stars. Accepted with ≥ 12 stars, rms < 2.5 px and, since 2026-12-21, 45 % of the bright stars found (step 2). When the named stars give no proved solution, starts from four-star patterns are tried (`skygeom.pattern_start`). The frame's lens is saved with it in `measure.json`; the placement in step 6 uses it. A frame measured with a lens that was fitted again later is measured again, and until then its meteors are not placed. Brightness factor of the frame, over its unsaturated stars:

$$k = \operatorname{median}_\star \frac{F_\star}{t_{\rm exp}\,L_\star},\qquad E = \frac{M}{k}$$

A meteor is shorter than the exposure, so its recorded light $M$ does not grow with $t_{\rm exp}$; a star's does. $E$ is therefore "the light a reference star of brightness 1 gives in 1 s" (model: extinction differences across the field are neglected). Track: line search over end offsets of ±30 px, then the block-wise refinement of Part A at S/N > 5 (RAW has no in-camera noise reduction), then `extract_streak`. Code: `compose_job._measure_frame`, `coarse_align`, `refine_track`, `extract_streak`, `photometric_factor`.

### Step 5: which meteors

Great circle of a meteor with ends $\mathbf a, \mathbf b$: normal $\mathbf n = \mathbf a\times\mathbf b/|\cdot|$. Radiant $\mathbf r$ (RA $112° + 1°/{\rm day}$ from 14 Dec 2026, Dec $+32.5°$, as Part C):

$$\delta = \arcsin|\mathbf n\cdot\mathbf r| \le 3°,\qquad \text{and the radiant's position on the circle is not between } \mathbf a \text{ and } \mathbf b.$$

One picture cannot show the direction of motion, so "moving away from the radiant" is the condition that the radiant lies behind the meteor, on the extension of its line. Duplicates: the same meteor seen by two co-located cameras has the same J2000 great circle (normals within 1°) and overlapping arcs (gap ≤ 0.5°); since 2026-12-28 also when the shorter trail lies within 0.2° of the longer one's circle and at least half of it beside the longer one (`_beside`, see `version_1_3_2.md`, part C; not used for the clock offsets). Clock offsets: for every two camera bodies, the time differences of such pairs within ±3 h are histogrammed (30 s bins); the same meteor piles up at the true offset, chance pairs spread out. Offsets are chained to the body with the most meteors (Olympus). Then pairs are linked when their corrected times agree within both exposures + 60 s; one per group is kept (not cut by the frame edge, then longest arc, then brightest). Code: `radiant_test`, `_same_meteor`, `select`, `pick`.

Filters (added 2026-12-20; since the evening of 2026-12-20 on page 6c, applied live among the meteors placed on the base). The page sends one set of rules; the server counts the result at once (`/api/compose/picks`), draws the picture with it (`/api/compose/view`) and the export uses the same rules (`--filters`, saved next to the TIFF). A meteor is kept when all hold: shower (Geminid, other, both); length $\ell_{\min} \le$ arc $\le \ell_{\max}$ in degrees of sky ($\ell_{\max} = 0$: no upper limit); brightness $\lambda = E/\text{arc} \ge$ the chosen percentile of $\lambda$ over all meteors ($E$ = `light_ref`, so all cameras share one unit); camera body and night among the ticked ones (a night is named by the date of its evening: times before noon count to the day before); not cut by the frame edge, if asked; verdict M or U. Duplicates are removed last: of each group of views of one meteor that passed, the longest is kept. Removing them first would drop a meteor whose longest view is filtered out although another view passes. On page 6c only placed views take part (`pick(..., among=placed)`): a meteor whose longest view lies outside the base's solved sky is shown with its longest placed view, where before it was lost. The brightness percentile is still taken over all sorted meteors. Code: `FILTER_DEFAULT`, `night_of`, `light_per_deg`, `pick`, `app.compose_picks`.

### Step 3: base picture → sky

No projection is assumed for the whole picture. In each square tile (side $T$ ≈ 16° of sky; box = tile + $T/4$ margin):

$$\mathbf u = \frac{\mathbf p - \mathbf p_c}{S},\qquad \mathbf g = C^{T}\,\mathrm{terms}_{\le 3}(\mathbf u),\qquad \mathbf v = \text{stereographic}^{-1}_{\mathbf c}(\mathbf g)$$

The map goes pixel → sky because that direction is smooth for every usual projection, also where sky → pixel is not (a cylindrical panorama near its pole, where the horizontal scale grows like $1/\cos$ latitude). Sky → pixel is solved by Newton steps. The degree is 1, 2 or 3 for < 30, 30–79, ≥ 80 matched stars.

Growth: the seed tile is predicted by the seed (a pattern start, or the local map at a picked star, below), with a search over scale ±27 % and turn ±12° about the seed's star. Each further tile is predicted by a solved neighbour and matched outward from the shared border in 150-px steps, so each step extrapolates the current fit only a little. Matching uses only the brighter detections (about 5 per list star): in grainy sky a noise speck lies within 2–3 px of almost any point. A tile must have ≥ 30 matched stars, rms ≤ 1.8 px, hold-out rms ≤ 2 px, and must agree with its source tile over their overlap (median ≤ 1.5 px, 90th percentile ≤ 4 px).

Trust, tested against the picture and not against the fit: each tile is split into 8 × 8 cells; a cell is trusted when at least half, and at least 2, of the bright list stars the tile puts there land within 1.5 px of a detected star (a map off by more than a few pixels gives the chance level, a few percent). A good cell with no good neighbour and at least 2 bad ones is not trusted. Cells with fewer than 2 bright stars take the verdict of their neighbours. Every tile that is returned has its own test; before 2026-12-20 a tile refitted a second time kept no test, so all its cells counted as trusted. Between tiles the directions are blended with tent weights × trust. Code: `basemap.Tile`, `fit_tile`, `trust_cells`, `solve`, `BaseMap`.

#### Blind start from four-star patterns (`patterns.py`, added 2026-12-19)

The first blind solve fitted one lens (stereographic or rectilinear) over a 2400-px window and matched triangles of the brightest stars against 173 named stars. On a stitched panorama there is no single lens, and in a stretched picture the brightest blobs are often not the brightest stars; it failed on both panoramas (10–11 votes against 7–9, four windows giving four different focal lengths). The new start uses no lens at all. Every usual projection keeps shapes over a small patch: conformal maps (stereographic, Mercator) exactly, fisheye and rectilinear frames near their centre nearly. So four stars a few degrees apart look, in the picture, like the sky moved, turned and scaled.

Code of four stars $A, B, C, D$, with $z$ the complex position (pixel $x + i y$, or sky $w$ in the stereographic plane about the quad's centre): the similarity $z \mapsto (z - z_A)(1+i)/(z_B - z_A)$ puts $A$ at 0 and $B$ at $1+i$; $C$ and $D$ land at $c'$ and $d'$, and

$$\mathbf h = (\operatorname{Re} c',\ \operatorname{Im} c',\ \operatorname{Re} d',\ \operatorname{Im} d')$$

does not change when the pattern is moved, turned or scaled. A mirrored picture uses $x - i y$. Index: all pairs $A, B$ of the star list 1.5–5° apart, with $C, D$ among the 3 brightest list stars inside the circle on $AB$: 1 153 588 quads, made in 2.2 s when first needed (not saved). Picture: for each trial scale (10 values, 7.5–288 px/deg) the brightest star in each cell of $1/\sqrt{0.45}$ deg (about the list's density), quads in up to 6 windows of 16°, codes in all 4 orders of $A, B$ and $C, D$, with and without the mirror; nearest index codes within 0.025.

A code match gives a trial map, which is checked by growing outward from the quad. In a Mercator panorama the scale changes like $\sec(\text{latitude})$, about 6 % over 4°, so a similarity from four stars misplaces the neighbouring list stars by 12.6 px (median, measured with the known map). The checks therefore use conformal maps with a scale gradient,

$$z = a_0 + a_1 w + a_2 w^2 \qquad (a_k \text{ complex}),$$

and a real quadratic at the end (for stretched projections):

```text
code match (4 picture stars ↔ 4 list stars)
        ▼
first look, all candidates of a window at once: similarity in closed form,
list stars within 1 quad size predicted, found among the bright stars within 3 + 0.02 d px
        │
        └─ ≥ 40 % found and ≥ 4 → kept (about 0.1 % of false code matches), best fraction first
        ▼
quick check: 1 quad size, conformal model refitted robustly, hits within 3 px
        ▼
full check: 1.6 and 2.4 quad sizes (conformal), 6° (real quadratic); at each step
        │
        ├─ match within a generous radius, fit the model, drop pairs far off (3 rounds)
        ├─ hits = list stars within 2.5 px, two-fold cross-check (fit on one half, count the other)
        │        against the brighter 5 detections per list star
        └─ need ≥ 35 % of the predicted list stars and ≥ 3 × chance + number of parameters
           (chance = Σ 1 − exp(−ρ π r²), ρ the density of detections around each prediction)
        ▼
start = the fitted map near the quad → the seed tile, as for two clicked stars → tiles grow as before
        │
        └─ no start grows → "give two stars by clicking" (the old window solve only with BASEMAP_WINDOW_FALLBACK=1)
```

#### Soft stars where a panorama is magnified (added 2026-12-19)

A panorama resamples its frames. Where its local scale $k$ (px per degree) is larger than in the frames, a star image is wider in proportion, and its centre is less sharp. In `pano_group02_abe_stretched.jpg` the middle of the sky has $k \approx 52$–61 px/deg and the top band 85–145 px/deg; there the stars are soft blobs 5–10 px wide. Two things failed there, one after the other.

Detection. The detector (`meteor_registration/stars.py`, not changed) is a matched filter for $\sigma \approx 1.2$ px. On the soft blobs it found 18 % of the stars that the same detector finds in the 1/8-size JPEG. `base_stars` now runs it also on copies reduced 2× and 4× (mean of $f \times f$ pixels), where those blobs are sharp again. A star found there with no full-size star within $2f$ px is added, and its centre is measured again on the full-size red channel, with a Gaussian window of width $0.6f + 0.4$ px. Against the full-size centres of the same isolated stars this gives median 0.05 px (2×) and 0.34 px (4×), against 0.36 and 0.98 px from the reduced copy alone. Group02: 81 869 + 4 344 + 632 stars; above $y = 1500$: 7 328 instead of 3 671.

Tolerances. With the new stars, local pattern starts found in the top band put 83–97 % of their list stars within 3 px of a detected star, but only 50–67 % within 1.5 px, the radius the trust test used. All position tolerances of the tile solve were set for sharp stars. They now scale with the local scale, in a second pass only:

$$\tau = \operatorname{clip}\!\left(\frac{k_\text{tile}}{k_\text{ref}},\ 1,\ 3\right),\qquad k = \sqrt{\lvert \det J \rvert},\quad J = \frac{\partial\,\text{pixel}}{\partial\,\text{sky plane}},$$

where $k_\text{tile}$ comes from the solved neighbour's map at the tile centre and $k_\text{ref}$ is the median over the tiles solved in the first pass. The match radii, the trust radius (1.5 px), the rms and hold-out limits, and the agreement limits between tiles are multiplied by $\tau$. The per-meteor local fit uses the $\tau$ of its tile for its match radii and also for its regions (250–600 px), which then hold the same area of sky. Tiles solved in the first pass are not changed (median difference 0.000 px).

```text
first pass: all tolerances as before (τ = 1)                       → same tiles as before
        ▼
k_ref = median local scale of the solved tiles
        ▼
each unsolved tile next to a solved one
        │
        ├─ τ = k_tile / k_ref from the neighbour's map
        ├─ τ < 1.2 and tried in pass 1 → skip
        └─ fit again with all radii × τ (at most 3)
        ▼
new tiles push their neighbours; consistency check with limits × the larger τ of each pair
```

Code: `basemap.base_stars`, `DETECT_SCALES`, `local_scale`, `Tile.tol`, `fit_tile(tol=…)`, `solve` (two passes), `local_fit`.

#### Star search block by block (added 2026-12-22)

The star search used to work on the whole base picture at once. For the 20015 × 22218 px panorama this took 8 min and about 45 GB of memory. It now works on overlapping blocks. This is a change of the implementation only: the detector, its limits and the measurement of the centres are the same.

```text
Open the base picture without reading it all (memory map, if the file allows it)      [CHANGED]
        ▼
Cut it into blocks of 3072 px, each with a margin of 384 px on every side             [NEW]
        ▼
For each block, up to 6 at the same time
        │
        ├─ block is black (outside a panorama) → skip it
        ├─ find the stars at full size and on the copies reduced 2× and 4×             (as before)
        └─ keep a star only if its centre lies in the block without the margin         [NEW]
        ▼
Put the stars of all blocks together, brightest first
```

Why the stars stay the same. The detector compares each pixel with a background measured in cells of 32 px. On the copy reduced 4× one cell covers 128 px of the picture. Block and margin are multiples of 128 px, so the cells of every block are the cells of the whole picture. The margin is three of the largest cells wide, so what lies beyond it does not reach the stars that are kept.

Measured, old search against new search on the same pictures:

| Base picture | Stars old | Stars new | Largest difference in place | Star search old → new |
|---|---|---|---|---|
| `20261215-P1047002.tif`, 3880 × 5173 px | 8085 | 8085 | 0.0000 px | 11 s → 12 s |
| `hm2_glow_bxt_nxt02.tif`, 8384 × 4910 px | 97,272 | 97,273 | 0.0000 px | 32 s → 16 s |
| `pano_geminids.tif`, 20015 × 22218 px | 509,681 | 509,682 | 0.0000 px | 8 min → 2 min 38 s |

No old star was lost. In each of the two large pictures one more star is found on the 4× copy. For the large panorama the whole of step 6a gives the same 94 tiles, the same fit error (0.33 px) and the same error on stars left out (0.40 px), and the two sky maps agree at all 5555 compared places. The whole step took 4 min 35 s and 8.1 GB of memory. The old run took 10 min 52 s and about 45 GB. The load of the PC during the old run is not known, so the gain in time is approximate. With another heavy job beside it the new step took 6 min 30 s.

Code: `basemap.BaseFile` (reads parts of the picture, the same values as `load_base`), `basemap.base_stars_blocks`, `compose_job.base`.

The tile size is now chosen from the smallest local scale among up to three pattern starts (the tile ≈ 16° there). A first start near the magnified top of the sky panorama alone gave 1152-px tiles, 23° lower down, and a few stars differed from the click map by up to 113 px.

#### Two stars picked by hand (added 2026-12-20)

When the blind start fails, the user picks two bright stars and names them. Two things were weak: the click itself (a star on a thumbnail, 4 px of picture per screen pixel), and the start made from it.

Picking. The page shows an overview and a 400 × 400 zoom window (1–16×, wheel, drag) of the full-size picture. A click in the zoom window is moved to the centre of the star there (`starpick.snap`). The centre is the peak of the background-subtracted linear luminance (smoothed with a 1.2-px Gaussian), then the centre of light in a Gaussian window that follows the star:

$$\mathbf x \leftarrow \mathbf x + 2\,\frac{\sum_j w_j I_j (\mathbf X_j - \mathbf x)}{\sum_j w_j I_j},\qquad w_j = e^{-\lvert \mathbf X_j - \mathbf x\rvert^2/2s^2},\qquad s = \operatorname{clip}(\sigma_\text{measured}, 1, 6)\ \text{px},$$

with $\sigma^2 = m_2 s^2/(2s^2 - m_2)$ from the windowed second moment $m_2$ (exact for a Gaussian star). So soft, magnified stars are centred as well as sharp ones. Of the stars within the search radius, the nearest one at least half as bright as the brightest there is taken; it is marked ambiguous when another star there is at least half as bright as the one taken. The same module (`starpick.py`, `web/starpick.js`) is shared with the Photoshop add-in, which picks in Photoshop and uses only the Python side (`snap`, `candidates`, `names_near`). Pixel convention everywhere: the centre of the top-left pixel is (0, 0). `--stars` takes `x,y,Name` or `x,y,ra_deg,dec_deg` (J2000).

The start. Before, the two stars gave a similarity map from the straight line between them (`click_seed`). On a panorama the scale changes along that line: on group02, Castor and Sirius are 50° apart; the line gives 60 px/deg, but at Castor the map has 84 px/deg and is turned by −29°. The first tile searches only ±27 % and ±12°, so the solve failed. Even the true local similarity at Castor misses list stars 300 px away by 6 px (median), because the scale changes quickly there. So the start is now made at one picked star $z_1$, from the stars around it (`basemap.click_start`):

```text
picked star z1 with sky direction v1; w = stereographic coordinate about v1
        ▼
trials: each detected star 40–150 px from z1 × each list star → m = (z − z1) / w
        │
        └─ only |m| within ×3 of the line's scale; both parities (mirror: conj(z − z1) = m w)
        ▼
count h: list stars that m puts within 150 px of z1 and that land within 4 px of a detected star
        │
        └─ rank by the chance probability P(X ≥ h), X ~ Poisson(λ), λ = n_in (1 − e^{−ρπ r_m²})
        ▼
grow the 30 best trials (patterns._grow): 250 px cquad, 400 px cquad, 500 px quad
        │
        ├─ each step: ≥ 35 % of predicted list stars found and ≥ 3 × chance + parameters (two-fold cross-check)
        ├─ passes → start = the grown model about z1
        └─ none passes → the other picked star; then the old line start
        ▼
tile size ≈ 16° at the smaller of the local scale and the line's scale (a magnified start gives too big tiles)
        ▼
first tile = the tile holding z1
        │
        └─ fails (mostly ground, an edge) → the 3 neighbouring tiles nearest to z1, one at a time, same start
        ▼
tile growth as before
```

Here $\rho$ is the density of detected stars around $z_1$ and $n_\text{in}$ the number of list stars predicted inside 150 px. Ranking by $P(X \ge h)$ and not by $h$ matters: a trial at a too small scale puts 148 list stars into the circle and gets 14 hits by chance; the true trial at Castor puts 8–15 there and gets most of them (chance ≈ 0.3). A vote in (log scale, angle) bins was tried first and rejected: at Castor the true bin got 12 pairs against chance peaks of 44.

### Step 6: the layer

Placement of one meteor: its 50-point sky track → base pixels $\mathbf q$ by the tile map, then a local affine correction fitted to the base's stars around the meteor, grown outward from it (250 → 350 → 450 → 600 px), so a corner where the tile map is off is corrected for the meteor itself:

$$\mathbf p_{\rm base} = \mathbf q + \mathbf a + A(\mathbf q - \mathbf q_0)$$

Every point of the meteor needs ≥ 4 matched stars within 250 px, and rms ≤ 1.6 px; otherwise the meteor is left out. This is the step the 17-Dec panorama work used at each meteor; here it starts from the tile map instead of a whole-picture formula.

Light: cut-out ÷ $k$. Colour: each pixel keeps its brightness $Y = \mathbf s\cdot\mathrm{LUM}$ and takes the trail's colour at its position along the trail (24 bins, smoothed over 2), because RAW colour at high ISO is noisy and lateral colour error of the lenses puts red and blue fringes on the two sides of a trail (seen on the first check sheet). Glow: `overlay_soft.soften_arrays` unchanged, approved settings (along 3, gate 2, noise ratio 0.65, double: core 0.3/1.5/κ 0.25, halo 1.6/7.0/β 2/reach 8/κ 0.35, γ 1, saturation 1.4, taper 2); the core and halo sizes are divided by $\rho$ so that they are the approved sizes in base pixels, and the size law uses $b = \lambda/\operatorname{median}\lambda$.

Glow split (added 2026-12-20). The approved double glow is

$$L_3 = L_2 + S\!\left[w(u)\left(g_c\,G_{s_c}*L_2 + g_h\,M_{a_h}*L_2\right)\right],\qquad w(u) = \sin(\pi u)^{p},$$

with $L_2$ the denoised trail, $u \in [0,1]$ the position along it, $G$ a Gaussian of width $s_c = 1.5\,b^{\kappa_c/2}$, $M$ a Moffat of width $a_h = 7\,b^{\kappa_h/2}$, $g = g_\text{ref}\,b^{\gamma-1}$, and $S(A) = (1-s)\,Y(A) + sA$ the saturation step. $S$ is linear, so the sum splits exactly into three parts:

$$T = L_2,\qquad C = S\!\left[w\,g_c\,G_{s_c}*L_2\right],\qquad H = S\!\left[w\,g_h\,M_{a_h}*L_2\right],\qquad L_3 = T + C + H.$$

Each part is warped on its own. The page then weighs them, $w_T T + w_C C + w_H H$, at once, with no rebuild. The sizes $\sigma_c, a_h$ change the blur itself, so the glow is made again (only the glow: see "Saved state"). Code: `meteorstate.glow_block`.

Pull warp, for each base pixel of the meteor's box:

$$\mathbf p_{\rm base} \xrightarrow{\ \text{local fit}^{-1}\ } \mathbf q \xrightarrow{\ \text{tile map}\ } \mathbf v \xrightarrow{\ K\ } \mathbf d \xrightarrow{\ \text{lens}\ } \mathbf p_{\rm src},\qquad I_{\rm base}(\mathbf p_{\rm base}) = I_{\rm src}(\mathbf p_{\rm src})\,\left|\det\frac{\partial \mathbf p_{\rm src}}{\partial \mathbf p_{\rm base}}\right|$$

The determinant is the area of one base pixel in source pixels, so the light of a meteor is kept. Display and export: $\text{out} = \text{gain}\cdot\tfrac12\,(\text{layer}/p_{\rm ref})^{\gamma}$, clipped to [0, 1]; with gain 1 and $\gamma = 1$ the median meteor's trail peak is white ($0.5/0.5 = 1$). The scale is $p_{\rm ref} = \kappa\,\operatorname{median}_m \hat T_m$ with $\kappa = 0.5$, where $\hat T_m$ is the 99th percentile of the luminance of meteor $m$'s trail over its pixels above $10^{-3}$ of its maximum (since 2026-12-20 16:45, the user's choice). The trail does not depend on the glow sizes, so a new glow size changes only the glow. Before, $p_{\rm ref}$ was the median of the 99th percentile of the trail + glows over each meteor's box; that moved with the glow sizes (×2.2 at size 0.25, ×0.32 at size 3), so every build rescaled the whole picture to its glow size. $\kappa = 0.5$ keeps the user's real build of 15:04 (core 0.65, halo 1.15) as it was: its old $p_{\rm ref}$ was 0.498 of the median trail peak (0.588 on the test copy, whose picture is therefore 18 % brighter in $p_{\rm ref}$ than before). Preview: Screen $1-(1-b)(1-m)$ of the base and the layer. Code: `compose_job._layer_meteor`, `trail_colour`, `render_out`, `screen`, `basemap.local_fit`.

#### Background of the exported layer: black or transparent (added 2026-12-21)

Let $m_c \in [0,1]$ be the exported layer in colour channel $c$ and $b_c$ the base. On black, the Screen blend mode gives $b_c + m_c(1-b_c)$. The transparent file holds a colour $C_c$ and an opacity $\alpha$ with $\alpha C_c = m_c$, so on black it looks the same. Because $C_c \le 1$, the smallest opacity that can carry $m$ is

$$\alpha = \max_c m_c .$$

It is used because it dims the base least. In Screen mode the transparent layer gives $(1-\alpha)b_c + \alpha\,[b_c + C_c(1-b_c)] = b_c + m_c(1-b_c)$: exactly the black version. In Normal mode it gives $m_c + (1-\alpha)b_c$, which is lower than Screen by $(\alpha - m_c)\,b_c$: zero for a white meteor and for the strongest channel, and larger for a coloured meteor over a bright part of the base. The TIFF stores $m$ and $\alpha$ as 16-bit numbers and marks the fourth channel as associated alpha (colour already multiplied by the opacity, ExtraSamples = 1), which Photoshop reads as transparency. So the RGB numbers of the two files are the same. The page remembers the last choice; without a typed name the transparent file ends in `_transparent`. Code: `layerview.LayerView.export(background=)`, `compose_job.py export --background black|transparent`, `web/main.js exportBg`.

| Check (9 meteors on the user's base of 2026-12-20 23:11, 3880 × 5173) | Result |
|---|---|
| RGB of the transparent file vs the black file | identical; $\alpha = \max_c m_c$ at every pixel; 99.3 % of the picture fully clear |
| Photoshop 2026 opens the transparent file | one see-through layer (not a Background layer), 16-bit, no extra alpha channel |
| Photoshop, 700 × 700 crop, Screen: transparent vs black | max difference 0.01 of 255 |
| Photoshop, same crop, Normal: transparent vs $m + (1-\alpha)b$ | max difference 0.01 of 255 |
| Normal lower than Screen, pixels with $\alpha > 5$ % | median 0.3, 99 % of pixels below 11, max 71 of 255; for the 245-meteor export on `hm2_glow_bxt_nxt02.tif`: 0.2, 5, max 173 |

#### Live meteor choice (added 2026-12-20)

The build places every meteor marked M or U once (all showers, every view of a meteor seen twice) and keeps each one's parts on their own. For a filter $f$ (the rules above) and strengths $w$ the page shows

$$\text{layer}_f(\mathbf p) = \sum_{m \in P(f)} \big(w_T\,T_m + w_C\,C_m + w_H\,H_m\big)(\mathbf p),\qquad P(f) = \texttt{pick}(f,\ \text{among the placed meteors}).$$

The old build summed the same terms once, over one fixed $P$; the new one only changes the order of the sums, so it is an exact rearrangement (up to the storage below). Two quantities of the build no longer depend on the choice: the median light per degree $\operatorname{median}\lambda$ of the glow's size law, and $p_{\rm ref}$ of the display, are both taken over all meteors. So a meteor's glow and the brightness scale stay the same when other meteors are switched on or off.

Storage. Meteor $m$'s parts are stored in its box only, divided by each part's maximum $s_{m,p}$ (so the values lie in [0, 1]), as float16 (11 significant bits). Each meteor is also stored at the levels $L = 2, 4, \dots, F$: one stored pixel is the mean over the $L \times L$ square of the level's grid. A mean keeps the light per base pixel, so the same display mapping applies at every level. The page draws the coarsest level $F$ for the whole picture (the overview) and, when it is enlarged, a detail of the visible part at the coarsest level not coarser than the zoom $z$ needs: $L = \max\{L_k : L_k \le \max(1, 1/z)\}$. Level 1 is exact. Above 1 the picture is approximate, because the display mapping is applied to the mean ($\overline{x^{\gamma}} \ne \bar x^{\gamma}$, and the clipping); the page says so below 100 %. The 16-bit export is always made from level 1, in bands of 1024 rows. Files are named by the build's time, so a build never writes over files the page still has open (Windows does not allow it); older builds' files are removed when they are closed. The reduced copies of the base (uint8, for the page only) are made once per base picture and shared by the full layer and the quick test: `compose/viewbase_<key>_L<L>.npy`, where the key is made from the base file's path, size and time. Code: `layerview.py` (`BlockWriter`, `reduce_block`, `ensure_base_levels`, `LayerView.picks`, `region`, `image`, `export`), `compose_job.layer`, `compose_job.export`, `app.layer_view`, `/api/compose/view`, `web/viewer.js`.

#### Saved state: a new glow size without placing the meteors again (added 2026-12-22)

One meteor's block is made in two halves (`meteorstate.py`). The first half does not depend on the glow sizes:

$$\text{RAW cut},\ \text{base stars} \;\rightarrow\; \{\,L_2,\ \text{path},\ (\mathbf q_0, \mathbf a, A),\ \rho,\ \lambda\,\}$$

$L_2$ is the denoised, coloured trail in camera pixels (only the box that holds light), $(\mathbf q_0, \mathbf a, A)$ the local star fit, $\rho$ the base pixels per camera pixel along the trail, $\lambda$ the light per length. It is saved in `compose/state/<base>/<cut>.npz`. The second half makes $C$ and $H$ from $L_2$ at the chosen sizes and warps the three parts. Meteors left out are saved too, with the reason.

A saved state is used only while its inputs are the same. The folder name `<base>` is a hash of the base's sky map and detected stars, the star list, the glow constants and the code (`meteorstate.py`, `basemap.py`, `skygeom.py`, `overlay_soft.py`). A second hash in the file covers the frame's lens, pointing and light scale, the meteor's length and the size and time of its RAW cut. The median light per degree is not saved: it enters in the second half.

Camera position of a base pixel. The chain base → sky → camera is smooth, so it is calculated on every 8th pixel in $x$ and $y$, and a cubic spline gives the pixels between. The spline is compared with the exact position at the middle of every 8 × 8 cell. Cells where it is off by more than 0.0005 camera px, and their neighbours, are calculated pixel by pixel. This happens at the borders between tiles of the sky map; without the test the largest error was 0.04 px.

Glow only where it can be seen. $C$ and $H$ carry the factor $w(u) = \sin^2(\pi u)$, which is zero beyond the two ends of the trail. So the box of the block is the trail's own box and the points nearer than the kernel's reach to the trail between its ends (`glow_box`). Before, it was the whole RAW cut plus the reach on every side. The widths follow $w$ as before: blurs at five fixed widths $r_j s$, $r_j = 0.15 \dots 1$, linear between them,

$$M_{a w} * L_2 = \sum_{j=1}^{5} \beta_j(w)\,\mathcal F^{-1}\!\left[\hat L_2\,\hat M_{r_j a}\right],$$

with $\beta_j$ the weights of the linear interpolation. The trail's transform $\hat L_2$ is now made once for the five kernels (`glows`). Both changes are exact rearrangements. The position $u$ along the trail is calculated on every 4th pixel, linear between.

Memory. A finished meteor with a halo of size 3 holds up to 70 MB. Before, all finished meteors could wait for the writer. Now at most three per worker are running or waiting, and fewer workers start when little memory is free (`layer_workers`).

#### Quick test of the glow (added 2026-12-20, page 6b)

A glow size changes the blur kernel itself ($G_{2\sigma} \ne c\,G_\sigma$ for any constant $c$), and the blur is made in the camera's pixels before the warp into the base. So a new size needs the glow of every meteor again. The quick test does this for a few meteors only. Let $P(f)$ be the meteors the filter of 6c keeps, among those the full layer placed. The test set is

$$Q = \text{the } N \text{ meteors of } P(f) \text{ with the largest } \lambda = E/\text{arc},\qquad N = 30 \text{ by default.}$$

Each meteor of $Q$ is placed exactly as in the full build, with the page's glow sizes, and stored in `compose/quick/`. The page then shows $\sum_{m\in Q}(w_T T_m + w_C C_m + w_H H_m)$ with the same display mapping. Two quantities fix how a meteor looks: the median light per degree $\operatorname{median}\lambda$ of the glow's size law, and the brightness scale $p_{\rm ref}$. The test takes both from the full layer. So with the same glow sizes a test meteor is the same as that meteor in the full layer, and the same strengths, brightness and stretch give the same look.

When no full layer of this base exists yet, $\operatorname{median}\lambda$ is still exact: it comes from the sorted meteors, not from the placement. But $p_{\rm ref}$ (0.5 × the median trail peak of all placed meteors) is not known. It is then estimated from the test meteors as $\hat p_{\rm ref} = 0.5 \times \operatorname{median}_{m\in Q}\,(\hat T_m / b_m)$, where $b_m$ is the meteor's light per degree over the median: the trail's peak grows with its light per length. This is an approximation. A single meteor's trail peak scatters by a factor of about 2 about this law (its width and the scale of its camera differ), so the estimate from the brightest is rough: on two full layers (real results, 315 meteors; test copy, 399) the brightest 10 / 30 / 60 gave 0.83 / 1.13 / 0.99 and 0.65 / 0.94 / 1.03 of the true $p_{\rm ref}$. Before 16:45 the estimate used the peak with glows, $\operatorname{median}(\text{peak}_m/b_m)$, and came out 0.55–0.83 of the true value. Without a full layer, $Q$ is taken from all sorted meteors that pass the filter, and they are tried brightest first until $N$ are placed. Code: `compose_job.quick`, `layerview.LayerView(run, sub="quick")`, `app.layer_view(run, "quick")`, `/api/compose/view?quick=1`, `web/main.js` (`renderQuick`, `showQ`), `web/viewer.js` (`showBox`).

## Kinds of choice

| Choice | Kind | Evidence or reason |
|---|---|---|
| Multi-family lens, same 8 parameters | exact for equisolid (= Part A); model for the others | round trip ≤ 3e-11 px; blind solve picks the family |
| Distortion shared, focal length and centre per frame | model (glass fixed; zoom, focus, temperature and stabiliser vary) | held-out frames from other nights: 92–99 % of the bright stars found |
| Share of bright stars found, limits 0.45 (frame) and 0.5 (lens) | selection rule; limits from 813 frames | 32 traps (mirrored, random stars): 0 accepted. Not caught: a lens wrong only near the edges (old Z 8 14 mm lens, 20 px at the edge: 86 %); below 90 % the log says so |
| Dense star list from Olympus frames | model (no catalogue on this PC; download needs permission) | scatter median 0.013° |
| Pixel → sky tile polynomial | numerical approximation | single frame: 0.26 px median vs the frame's own solution |
| Blind start from four-star patterns | numerical search; the check's models are a model choice (conformal to second order, then a real quadratic) | true candidates 299 of 300 accepted; 6 controls (random dots, scrambled stars) 0 starts |
| Stars also from copies reduced 2× and 4×, centres measured again at full size | numerical (detection) | same isolated stars: 0.05 px (2×), 0.34 px (4×) from the full-size centre |
| Tolerances × local scale ratio in a second pass | model of "star images widen with the panorama's magnification" | top band of group02: 71 % of list stars within 3 px of a detected star (1 % by chance); first-pass tiles unchanged |
| Trust from bright-star hits | model of "this part of the map is right" | named stars: ≤ 1.6 px where trusted, up to 27 px where not |
| Local fit at each meteor | numerical approximation (affine over 600 px) | 15 of 20 reference meteors within 1.8 px of the 17-Dec placement |
| $E = M/k$ | physical model | neglects extinction differences across the field |
| Colour along the trail only | model change (removes colour across the trail) | check sheets before and after |
| Glow sizes in base pixels | look choice, follows "like the add-in stars" | needs the user's eye |
| Glow split into trail, core and halo | exact rearrangement ($S$ is linear) | $T + C + H$ vs $L_3$: 1.6e-7 of the peak on 10 meteors |
| Every meteor placed once, the choice summed on request | exact rearrangement (order of the sums) | 6 meteors placed again directly: equal within 2.4e-4 of the peak (float16) |
| Parts stored as float16, divided by their maximum | numerical approximation | light of each of 399 meteors: within 3e-5 of the build's own sum |
| Place and denoised trail saved and used again | exact (the same numbers, stored without loss) | read back: identical |
| Camera position from a tested cubic spline (8 px grid, limit 0.0005 px) | numerical approximation | 75 meteors against every pixel exact: worst 0.0007 px |
| Halo blur with one transform of the trail for all kernels; the block's box without the parts where $w(u) = 0$ | exact rearrangement (single precision) | made-up trails, also kernels wider than the box: 2e-7 of the peak |
| Position along the trail from path points 12 px apart, on every 4th pixel | numerical approximation | with the spline: each part against the build before, 60 meteors on the panorama and 13 on the photo, sizes 0.25 to 3: worst 0.07 % of its peak |
| Overview and details at levels 2, 4 (means) | numerical approximation of the display (exact at level 1) | light kept at every level within 4e-5; alignment of level 1 and level 4: smallest difference at zero shift |
| Glow size law and $p_{\rm ref}$ from all meteors, not from the chosen ones | look choice (a meteor looks the same whichever others are shown) | median light per degree on group02: 8.03e-4 (all) vs 9.0e-4 (Geminids only) |
| Part strengths and sizes on the page | look choice (1 = approved) | needs the user's eye |
| Quick test: the $N$ brightest meteors, with the full layer's size law and $p_{\rm ref}$ | exact (the same placement, the same scale) | 30 test meteors vs the same meteors in the full layer: identical (difference 0) |
| $p_{\rm ref}$ from the trail's peak, × 0.5 | look choice (the user's, 16:45): a glow size changes only the glow | the trail peak is the same at sizes 0.25, 1, 3 (8 real meteors) |
| Quick test with no full layer: $p_{\rm ref}$ from the test meteors' trail peaks | numerical approximation (empirical, fitted on two layers) | see Evidence |
| Filters, then duplicates (longest placed view) | selection rule | page count = count by hand (240 = 240) |
| Star centre by adaptive Gaussian moments | numerical (measurement) | synthetic stars σ 1.2–5 px: 0.02 px median |
| Start at a picked star from trial matches | numerical search; models as in the pattern start | 5 pairs on group02: start within 0.3–1.4 px (median, 300 px) of the blind map |
| Pull warp × area ratio | exact (to interpolation) | light kept: median 1.000, 5–95 % 0.999–1.001 |

## Evidence

### Steps 2 and 4 again, 2026-12-21: four lenses corrected

| Camera | Focal length, old → new | Bright stars found, old → new (median over frames) | Fit rms, new | Held-out frames, new |
|---|---|---|---|---|
| A7C II | 2738 → 2841 px (2830 px in the earlier files) | 7 → 95 % | 1.09 px (24 171 pairs) | 92–94 % |
| R6 24 mm | 3617 → 3735–3743 px | 20 → 95 % | 0.91 px (17 574) | 96–98 % |
| Z 7_2 14 mm | 3253 → 3306 px | 11 → 99 % | 0.95 px (27 841) | 98–99 % |
| Z 8 14 mm | 3290 → 3300 px (edge distortion) | 86 → 99 % | 1.00 px (22 302) | 98–99 % |

The other four cameras were tested frame by frame with their stored solutions (592 frames): 54–99 % of the bright stars found, median 85–97 %. They were kept.

Measured again: 226 frames (225 of these four cameras, and one Z 8 frame whose verdict had changed). All 815 frames are now solved, also LE3A9921 (its stored direction was wrong by 178°) and the four Canon frames never solved before; these five needed the four-star patterns. In every frame measured again at least 87 % of the bright stars are found.

| Camera | Meteors | Shift on the sky: median / 90 % / largest |
|---|---|---|
| A7C II | 134 | 0.60° / 1.43° / 1.91° |
| R6 24 mm | 89, of these 4 new | 0.26° / 0.36° / 0.40° (LE3A9921: 99°) |
| Z 7_2 14 mm | 2 | 0.25° / 0.28° / 0.29° |
| Z 8 14 mm | 2 | 0.03° |

Independent checks. (1) The separate solver `sky_solve` (another program, no shared lens): over 95 % of the picture the two agree within 0.004–0.09° (median 0.002–0.02°), on 18 frames. (2) The same meteor seen by two cameras must lie on one line. Largest distance of the shorter track from the longer one's great circle, median (largest):

| Cameras | Pairs | Old | New |
|---|---|---|---|
| Olympus + A7C II | 30 | 0.19° (0.48°) | 0.03° (0.07°) |
| R6 + A7C II | 17 | 0.46° (1.66°) | 0.02° (0.04°) |
| A7C II + A7R V | 8 | 0.32° (1.10°) | 0.02° (0.04°) |
| Olympus + Z 8 | 8 | 0.02° (0.03°) | 0.02° (0.03°) |

Step 5 again: 881 meteors, 537 Geminids, 344 others. With the right positions 62 meteors are recognised as seen by two or more cameras, before 37. So 815 are kept (482 Geminids), before 841 (499). Three Z 8 meteors marked N on 2026-12-20 at 13:42 are no longer in the results.

Exports made before (57 px per degree): `geminids_245meteors.tif` had 108 meteors shifted (median 19 px, largest 109 px) and showed 19 meteors twice; `meteor_layer_120meteors_…tif` 49 shifted and 10 shown twice; `others_4-updeg_22meteors` 3 shifted; `geminids_8meteors.tif` none. `geminids_229meteors_corrected.tif` replaces the first: same base, filter, strengths and glow sizes (0.65, 0.65). 245 − 19 second views + 3 meteors with corrected positions = 229. On 130 Olympus meteors the new file is 1.019 times as bright as the old one at 0–10 px from the trail; the brightness scale $p_{\rm ref}$ changed from 1.235e-6 to 1.204e-6, which predicts $(1.235/1.204)^{0.76} = 1.019$. Picture: lens_fix_before_after.jpg.

The layer on `20261215-P1047002.tif` (9 meteors) is not affected: built again on a copy, it has the same meteors on the same paths.

The old results are in `compose/backup_20261221_old_lenses/`. The tables below are from before this correction; the rows of these four cameras are the wrong lenses.

### Step 2 (lenses, `runs/Geminid`, 7 groups, about 7 min; 2026-12-18)

| Camera | Lens | Focal length | Fit rms | Held-out frame |
|---|---|---|---|---|
| E-M1 III 8 mm | equisolid | 8.0 mm (2398.6 px) | 0.66 px (37 671 pairs) | 0.76 px |
| A7C II (no focal length in file) | rectilinear | 14.0 mm | 1.28 px | 1.74 px |
| R6 24 mm | rectilinear | 23.6 mm | 1.09 px | 1.53 px |
| A7R V 20 mm | rectilinear | 19.4 mm | 0.97 px | – (3 frames) |
| A1 II 14 mm | rectilinear | 14.4 mm | 1.06 px | 1.42 px |
| Z 8 14 mm | rectilinear | 14.3 mm | 1.02 px | 1.63 px |
| Z 7_2 14 mm | rectilinear | 14.1 mm | 1.26 px | 1.65 px |

Olympus lens vs the August calibration (JPEG geometry): 0.29 px median for θ < 30°, 0.53 for 30–60°, 0.88 for 60–75°, 1.77 px (max 3.3) for 75–85°. Not resolved which is closer to the truth at the edge; steps 3–6 use the December lens and the December star list together, so they are consistent with each other.

### Step 4 (measure, 791 frames, 14.7 min)

787 of 791 frames solved (4 Canon frames not: LE3A9979, 9989, 9992, 0008); frame rms median 0.98 px, 90th percentile 1.64, max 1.81. 852 of 852 meteors measured (pieces joined); 714 with the refined track, 41 with the finder's own ends (faint). Check sheets: `compose/cuts/thumb_*.jpg`.

### Step 5 (select, `runs/Geminid`)

Update 2026-12-20: 101 more Nikon Z 8 frames (`F:\Geminid\Nikon_Z8A`, 15.5 mm, 8 s) were searched and checked (25 M, 3 U). Their lens (step 2): rectilinear, f = 3489 px (15.1 mm), rms 1.00 px, hold-out 1.09 px on 1978 stars. Step 4: all 26 frames solved, 880 of 880 meteors measured. Step 5 now: 880 meteors, 531 Geminids, 349 others, 37 duplicate groups, 841 kept. 8 of the 28 Z8 meteors were also seen by the Olympus; from them the Z8 clock is 3648 s behind the Olympus (the Sony A7R V: 3712 s). The numbers below are from 2026-12-18, before this update.

852 meteors: 513 Geminids, 339 others. Clock offsets against the Olympus: Sony A7C II +44 s (16 meteors seen by both), Canon R6 −3268 s (via the Sony, 6 meteors), Sony A7R V −3712 s (4 meteors). Closure: A7R V − Sony = −3758 s measured, −3712 − 44 = −3756 s expected. 30 duplicate groups (Olympus + Sony A7C II 15, Canon + Sony 6, Olympus + A7R V 3, Sony + A7R V 3, one of three cameras, two others); 821 meteors after keeping one per group (488 Geminids). In all 30 groups every member got the same Geminid verdict, although the tracks come from different cameras, lenses and frame solutions.

Filters (2026-12-20): the page's count for Geminids, 2–10°, the faintest 30 % left out, no Sony A7C II, one per duplicate group was 240 meteors; a count by hand from `select.json` with the same rules gave 240. The length histogram on the page shows all meteors (grey) and the chosen ones (blue).

### Step 3 (base)

| Base | Seed | Tiles | Fit / hold-out rms | Independent check |
|---|---|---|---|---|
| **Blind start from star patterns (2026-12-19)** | | | | |
| Olympus frame PC110508, asinh-stretched | patterns: start in 3.3 s (121 of 127 list stars) | 47 of 48 | 0.67 / 0.70 px | vs the frame's own RAW solution: 10 681 stars, median 0.24 px, p90 0.56, max 2.32 |
| the same frame mirrored | patterns, marked mirrored (97 of 104) | 47 of 48 | 0.67 / 0.72 px | vs the mirrored RAW solution: median 0.23 px, p90 0.53 |
| `pano_sky_abe_stretched.jpg` (10474 × 2934) | patterns: start in 5.9 s | 43 of 56 | 0.80 / 0.86 px | vs the map from two clicked stars: 3495 stars, median 0.00 px, 99.8 % within 2 px |
| PTGui PNG (10676 × 4650) | patterns: start in 8.5 s | 37 of 78 | 0.82 / 0.91 px | vs the click map: 3706 stars, median 0.09 px, 98.8 % within 2 px; the 45 that differ lie at the top edge, where neither map lands on a detected star |
| `pano_group02_abe_stretched.jpg` (10546 × 6578) | patterns: start in 6.7 s | 41 of 104 | 0.80 / 0.91 px | 81.7 % of 4200 list stars within 1.5 px of a detected star (1.3 % if moved at random); clicks on Betelgeuse + Rigel fail here (first tile in the badly detected top band) |
| Re-run after the soft-star changes (2026-12-20), same pictures | tile size from the smallest scale of 3 starts; second pass added 0 tiles on all three | frame 59 of 63 (640-px tiles); sky 42 of 56; PTGui 37 of 78 | frame 0.68 / 0.73; sky 0.80 / 0.84; PTGui 0.82 / 0.91 px | frame vs RAW solution: median 0.23 px, p90 0.56; sky vs click map: median 0.03 px, 99.8 % within 2 px; PTGui vs click map: median 0.09 px, 99.0 % within 2 px |
| `pano_group02_abe_stretched.jpg`, stars also from 2× and 4× copies | patterns: start in 3.9 s | 50 of 104 | 0.86 / 0.87 px | top band (y < 2000): 69.6 % of list stars within 1.5 px of a detected star (49.5 % before) |
| the same, with the second pass (tolerances × 1.7–2.6) | patterns, 3 starts; tile 832 px | 64 of 104 (14 added, 1 dropped) | 0.88 / 0.93 px (added tiles: rms 1.2–2.4, hold-out 1.4–3.7 px) | newly trusted sky (466 list stars): 39 / 71 / 83 % within 1.5 / 3 / 4.5 px of a detected star, 0 / 1 / 2 % if moved by ~20 px; first-pass tiles: median change 0.000 px; per-meteor local fit at 25 random points of the top 832 px: 25 of 25, rms 1.74 px |
| **Trust test fixed (2026-12-20)**, found by the Photoshop add-in's cross-check on its pano02 copy (their map: 864 catalogue stars at 0.20 px median): trusted stars off by 13–23 px at 8 spots | every returned tile tested; good cell needs ≥ 2 hits; lone good cells among bad ones dropped | add-in pano02 32 of 72; group02 59 of 104; sky 43 of 56; PTGui 37 of 78 | 0.78 / 0.87; 0.85 / 0.92; 0.77 / 0.84; 0.80 / 0.91 px | trusted list stars whose 9 nearest have a median miss > 4 px: add-in 18 → 7 (worst 8.4 px), group02 141 → 0, sky 1 → 0, PTGui 1 → 1; p99 miss 8.5 → 4.6, 13.0 → 4.4, 3.9 → 3.3, 5.2 → 3.7 px. Trusted cells −6 to −26 %; the removed cells put 64–70 % of their list stars on a detected star, the kept ones 86–90 %. Frame vs RAW unchanged (0.23 px) |
| **Start from two picked stars: local map (2026-12-20)** | | | | |
| `pano_group02_abe_stretched.jpg`, Castor + Sirius (50° apart; before: not solved, the line start was ×1.40 and −29° off at Castor) | 45 of 93 list stars at 83.7 px/deg (the line: 60.0); tile 960 px; first tile (1, 4) failed, (1, 5) used | 46 of 77 | 0.87 / 0.98 px | vs the blind map (trust fixed): 4392 stars, median 0.13 px, p99 1.41, max 4.2; 4898 trusted list stars (blind 4828); block-error stars 0 |
| the same, Betelgeuse + Rigel (before: not solved) | 61 of 127 at 80.6 px/deg (the line: 67.9); tile 1088 px | 42 of 70 | 0.89 / 0.99 px | vs the blind map: 4452 stars, median 0.14 px, p99 1.54; 5091 trusted list stars; block-error stars 0 |
| PTGui PNG, Regulus + Procyon | 88 of 100 at 45.2 px/deg (the line: 49.6); tile 704 px; first tile (3, 6), mostly ground, failed; (3, 7) used | 52 of 112 (line start before: 45 of 98) | 0.75 / 0.86 px | vs the blind map (trust fixed): 3241 stars, median 0.12 px, p99 0.84; 8 stars flagged at the left edge above the horizon, where 5 of 13 list stars sit within 1.1 px of a detected star and the others are not detected (haze), so probably not a map error |
| `pano_sky_abe_stretched.jpg`, Regulus + Procyon | 87 of 97 at 45.2 px/deg; tile 704 px; first tile (3, 6) failed, (2, 6) used | 47 of 75 (line start before: 43 of 56) | 0.78 / 0.87 px | vs the blind map: 2942 stars, median 0.11 px, p99 1.08; block-error stars 0 |
| From the page: Castor + Sirius picked in the zoom window and named | as the first row | 46 of 77 | 0.87 / 0.98 px | 1.1 min for the whole step (the stars are now found once, not twice) |
| Blind solve of the sky panorama again, same code (regression) | 3 pattern starts, tile 768 px | 43 of 56 (same) | 0.77 / 0.84 px | vs the blind map of 2026-12-19: median 0.04 px, p99 0.94; block-error stars 0 |
| `pano_group02_abe_stretched_small.jpg` (1318 × 822) | patterns: 3 starts (71 found vs 8.7 by chance, cross-checked) | 0: tiles do not grow (pixel limits) | – | not solved; reaches "click two stars". The 3 starts are true: scaled × 8 they put 57–76 % of their list stars within 6 px of a full-size star (with the 2×/4× stars; chance 0–9 %) |
| **Before (first blind solve)** | | | | |
| Olympus frame PC110508, asinh-stretched | blind window (20 votes vs 9) | 132 of 154 | 0.64 / 0.69 px | vs the frame's own RAW solution: 9958 stars, median 0.26 px, p90 0.57, max 2.87 |
| PTGui panorama (10676 × 4650, PNG) | blind failed (10 vs 9 votes); two clicked stars | 45 of 98 (ground and edges unsolved) | 0.78 / 0.83 px | named stars in trusted parts ≤ 1.6 px (Alphard 2.1); 17-Dec map ≤ 1.7 (ξ Dra 3.9) |

Panorama vs the 17-Dec placement of 20 meteors (which itself fitted ~600-px local star fits, median 0.76 px): 15 placed, median difference 1.03 px, max 1.79 px; 5 left out by the star check near the meteor (the old method placed them).

### Step 6 (layer on the panorama, Geminids, from the page)

499 picked, 205 placed (198 not on the panorama's solved sky, 86 failed the local star check, 10 not fully inside); local fits median 138 stars, 0.89 px rms; 50 s. Light kept by the warp: median 1.000 (5–95 %: 0.999–1.001) while the scale changes by 0.55–1.71. TIFF: uint16 RGB, 10676 × 4650 like the base, 95 % black, equal to the saved linear layer within 0.53 of one 16-bit step. The Geminids in the preview point back to one area of the sky (an independent sign that both the placement and the step-5 test work).

Pictures of this test: check sheet (base | base + layer, full resolution), Screen preview (brightness 0.70, stretch 0.75), solved tiles (green: trusted sky; yellow: named stars where the map puts them). The test panorama is the dark PNG of the 17-Dec work, not a stretched base.

Pattern search, measured on `pano_sky_abe_stretched.jpg` with the click map as truth (trial scale 50 px/deg): of the bright stars picked per cell only 34 % are list stars (stretched-picture brightness order), but 2464 picture quads are true list quads; their codes differ from the index by 0.020 (median), 76 % within the tolerance 0.025. Controls (must give no start), 10 trial scales each: random dots in a panorama (52 785) and a frame (20 000), the panorama's stars each moved at random by up to 40 px, random dots in the small JPEG: 0 starts, in 13–60 s; the closest rejected candidate reached 0.64–0.91 of the needed count.

Glow split (2026-12-20). On 10 meteors $T + C + H$ equals the old one-piece $L_3$ to 1.6·10⁻⁷ of the peak. A Geminid-only layer on group02 (blind map after the trust fix): 488 picked, 242 placed (161 not on solved sky, 82 failed the local star check, 3 not fully inside), local fits median 165 stars at 0.87 px rms. Light of the three parts summed over the layer: trail 1.82, core 0.37, halo 1.96 reference units (about 44 / 9 / 47 %). Previews with strengths (1,0,0), (0,1,0), (0,0,1), (1,0,3) and a TIFF with (1, 0.5, 2) were written; the TIFF is uint16 RGB 10546 × 6578, 96 % black. The soften step costs about 2.3× more time per meteor than before (one blur per part).

Live meteor choice (2026-12-20, test copy of the results with the group02 base solved from Castor + Sirius, 852 sorted meteors). Build of every meteor marked M or U: 399 of 852 placed (289 not on the solved sky, 158 failed the local star check, 6 not fully inside), 1.8 min from the command line; 2.7 min from the page with core size ×1.2 while the page was in use. Files: 2.4 GB (meteor parts 1.63 GB at full size, 0.41 at ½, 0.10 at ¼; the base at three levels 0.27 GB). Checks:

| Check | Result |
|---|---|
| Light of each stored meteor vs the build's own sum, per part | max relative error 2.9e-5 (median 3.6e-6), 399 meteors |
| Light kept by the reduced copies, $L^2 \sum(\text{level } L) / \sum(\text{level } 1)$ | level 2: within 2.1e-5; level 4: within 4.0e-5 |
| 6 meteors (largest to smallest) placed again directly, compared pixel by pixel with the stored ones, strengths (1,0,0), (0,1,0), (0,0,1), (1, 0.5, 2) | max difference 1.8–2.4e-4 of the meteor's peak (float16); nothing outside the meteor's box |
| Level 1 averaged over 4 × 4 vs level 4, through the page's endpoint (layer only, no clipping) | mean difference 0.10 of 255 at zero shift; 0.16–0.30 at a shift of one pixel |
| 16-bit export vs one full-size sum of the same meteors | identical (max difference 0 of 65535); with strengths (1, 0.5, 2) and Geminids only, written from the page: 240 meteors, all Geminids in its list, identical as well |
| A new build from the page | the page closed the old build's files first, so the build removed them; the picture switched to the new build by itself |

Quick test of the glow (2026-12-20, same test copy, full layer with core size ×1.2 present). Checks:

| Check | Result |
|---|---|
| Test set = the 30 brightest (light per degree) of the 240 Geminids on the full layer | yes, the same 30 |
| Each stored part of each test meteor vs the same meteor in the full layer, same glow sizes | identical (difference 0) |
| $\operatorname{median}\lambda$ and $p_{\rm ref}$ | taken from the full layer: equal |
| No full layer (a copy of the results without it): $\hat p_{\rm ref}$ / $p_{\rm ref}$ | rule before 16:45: 0.81 (63 meteors tried to place 30); trail rule since 16:45: 1.12 for 30 meteors, 0.66 for 10; $\operatorname{median}\lambda$ equal |
| Other estimates of $p_{\rm ref}$ tried on the full layer's numbers | brightest 10: 0.55, brightest 60: 0.83; 20 meteors at evenly spaced places of the build's order (in effect a random sample; it was meant to be spread over the brightness, but the ranking field was missing): unbiased but 0.6–1.4 (10–90 %) |

Time: 30 s from the page for the 30 brightest Geminids (about 7 s to start the workers; the long bright meteors are the slow ones), 44 s with no full layer. Files: 0.33 GB for 30 meteors. On the page: Test the glow with core size ×1.2 built and showed the new test; ◀ ▶ centred each test meteor; switching to 6c showed the full layer at the same place. A new full build from the page after the change: 399 of 852 placed again in 2.1 min, $p_{\rm ref}$ unchanged (1.336e-6); it reused the shared reduced base and removed the old build's own copies; the 30 test meteors were again identical to the same meteors in it. While a test or a build runs, the page asks for no picture of that layer (the build removes the old files when it starts) and keeps the last picture, with a note; afterwards the new one is shown at the same place and zoom.

Glow size check (2026-12-20 16:32, the 8 brightest meteors of the real results on the pano_sky base, placed by the quick test at size factors 0.25, 1 and 3 for both glows). Distance from the trail's line that holds half of a part's light: core 1.2 / 1.7 / 3.3 px and halo 1.8 / 4.6 / 12.6 px for the brightest meteor; over the 8 meteors the halo's half-light width grows 2.76× from size 1 to 3 (range 2.71–2.93; 3 for a bare line, less because of the trail's own width) and the core's 2.02×. The light of each part is kept, so its peak falls as it widens: halo peak at size 3 is 0.27–0.37 of that at size 1. Picture: glow_size_check.jpg (three meteors; the user's settings of 15:56 on the base, and the approved look as layer only; one brightness scale for all sizes). Finding: the full build's $p_{\rm ref}$ (median over meteors of the 99th percentile of $T + C + H$ in the meteor's box) depends on the glow sizes: the median of these peaks is 2.2× higher at size 0.25 and 0.32× at size 3 than at size 1. So each full build rescales the whole picture to its glow size; the trail's own peak (99th percentile of $T$ on its pixels) does not change with the sizes. Ratio $p_{\rm ref}/\text{median trail peak}$: 0.52 on the real build of 15:04 (core 0.65, halo 1.15), 0.61 on the test copy (core 1.2, halo 1).

Brightness scale from the trail (2026-12-20 16:45, test copy, 399 placed). Two full builds, core 1.2 / halo 1 and core 3 / halo 3: the same 399 meteors, every trail peak identical (difference 0), so $p_{\rm ref}$ is the same (1.1084e-6 with the final rule); the old rule would have given 1.336e-6 and 0.429e-6. The final rule against the old scale: 0.5 × median trail peak = 1.004 of the old $p_{\rm ref}$ on the real build of 15:04 (its look is kept) and 0.83 on the test copy (its picture is brighter). Mistake found on the way: a first calibration of the estimate without a full layer ranked the meteors by a field that the stored meteor records do not have, so its "brightest" were arbitrary meteors; the quick test placed with it came out 3.5–4× too high, and the calibration was redone ranked by $b$.

Speed (this PC, 399 placed meteors): a filter 0.2–5 ms; the whole-picture overview (2636 × 1644) 80–150 ms to draw plus about 20 ms for the JPEG, 150–310 ms seen on the page; a detail at 100 % of 1600 × 1000 px about 110 ms, of 3200 × 2000 px in the densest part of the sky 0.4–0.7 s (22 Mpx of meteor boxes overlap it); the full-size export 5 s.

The old single-sum build of 10:43 cannot be compared pixel by pixel with this one: the test copy's base was solved again at 11:15 (two picked stars), after it. 211 meteors were placed by both builds; 31 only by the old one (a different map), 188 only by the new one (other showers and every view of a duplicate). The glow size law now uses all meteors: median light per degree 8.03e-4 (all) instead of 9.0e-4 (Geminids only), so $b$ of every meteor is larger by 1.12 and its glows are slightly wider than in the Geminid-only build: halo $a_h \propto b^{0.175}$, 2.0 % wider; core $s_c \propto b^{0.125}$, 1.4 % wider (the glow strengths do not change, $\gamma = 1$).

Saved state (2026-12-22, test copies of the results; panorama 8384 px wide with 493 placed meteors, photo with 13). New code against the code before, meteor by meteor, full resolution:

| Base | Glow sizes (core / halo) | Meteors compared | Largest difference of trail / core / halo, share of the part's peak |
|---|---|---|---|
| panorama | 0.65 / 0.65 | 60 (the 10 longest, 50 random) | 0.034 % / 0.041 % / 0.029 % |
| panorama | 1 / 1 | the same 60 | 0.029 % / 0.028 % / 0.029 % |
| panorama | 3 / 0.25 | the same 60 | 0.037 % / 0.031 % / 0.030 % |
| panorama | 3 / 3 | the same 60 | 0.028 % / 0.032 % / 0.066 % |
| panorama | 0.25 / 3 | the same 60 | 0.028 % / 0.028 % / 0.066 % |
| photo | 0.65 / 0.65, 1 / 1, 3 / 3 | all 881, 13 placed | at most 0.041 % / 0.042 % / 0.051 % |

Every meteor was placed or left out as before, for the same reason; paths equal, light of each part within 3e-5. Whole step on this PC, 10 workers, with the start of the workers and the preview:

| Step | Before | Now |
|---|---|---|
| Panorama, first build on the base (size 0.65) | 102 s (placing only) | 33 s |
| Panorama, new glow size 0.65 / 1 / 3 | about the same / longer | 14 / 16 / 40 s |
| Files of the panorama's layer, size 0.65 / 3 | 1.2 / 5.2 GB | 0.7 / 2.5 GB |
| Quick test, 30 meteors, button | 26–55 s | 8 s with saved states |
| Quick test, glow slider moved | (button) | 1.6–1.9 s on the page (4.4 s at size 3 / 3), about 7 s the first time |
| Memory of the worker processes, size 3 | the pool was ended (first test version) | at most 2.3 GB |

The times were measured while other programs used 17–19 % of the processor. The comparison uses the parts before they are stored; storing them as float16 adds a rounding error of up to 0.05 %.

Checks of the saved state: read back identical; a damaged or empty file, a changed pointing, light scale, lens or RAW cut → made again; another base or star file → another folder; clean-up keeps the two newest folders. Checks on the page: the last slider position wins when it is moved during a request; a full build started while the helper runs (14 s) ends the helper first; 6b works again afterwards; a lost worker → the request is repeated by itself; no helper process is left after the app is stopped.

Mistake found on the way: the helper first read its requests from the standard input directly. On Windows no new worker can start while a thread waits there, so its workers hung or ended at once. The requests now use a handle of their own (`glowserver`).

Star picker (2026-12-20). Synthetic Gaussian stars ($\sigma$ = 1.2, 2, 3.5, 5 px, S/N ≈ 50), clicks up to 6 px off: all found, centre error median 0.02 px, max 0.07 px, $\sigma$ measured within 2 %. On group02: 48 named stars on trusted sky, clicks up to 8 px off: all snapped, snap vs the map's position median 0.91 px, p90 1.95, max 3.25 px (the largest at soft, saturated stars: Aldebaran, Sirius). Isolated detected stars, clicks up to 6 px off: middle of the sky 0.62 px median from the detector's centre; the soft top band 3.1 px median (there the two centre measures differ; neither is checked against truth). First load of the 10546 × 6578 JPEG 3.9 s, then a crop 33 ms, a snap 1–2 ms. On the page: Castor and Sirius picked in the zoom window, named, and sent to the solve.

## Rejected on the way (step 3)

- Sky → pixel polynomials per tile: off by 4–31 px in the panorama's upper rows. Replaced by pixel → sky.
- Matching against all detections: noise specks within 2–3 px pulled whole tile parts onto wrong positions. Replaced by the brighter detections only.
- Trust from the matched stars, and filling star-poor cells from any good neighbour: wrong parts were trusted. Replaced by the bright-star test with a chance level.
- Blind start, checks with a similarity from the four stars: in a Mercator panorama it misplaces the neighbouring list stars by 12.6 px (median), so 0 of 300 true candidates passed. A conformal model with a scale gradient ($z = a_0 + a_1 w + a_2 w^2$) instead.
- Blind start, one tight match radius and a plain refit: 20 of 300 true candidates passed; a generous radius then robust refit then tight count: 299 of 300.
- Blind start, chance level from predictions moved by a few radii, hits counted on the stars the model was fitted to: near the picture edge the moved points left the picture, and a 12-parameter fit can bend onto random stars. Replaced by chance from the local density and a two-fold cross-check (same 299 of 300 true candidates pass; all controls still 0).
- Blind start, checking candidates one by one in Python: 56 s per window. A vectorized first look on all candidates of a window rejects about 99.9 % of false code matches first; a full failing search over 10 trial scales takes 13–60 s.
- Soft stars, a direct measure of the star width per tile (flux-weighted second moment, 21 × 21 px): it rose only from 2.6 px (middle) to 3.8 px (top) of group02, while the local scale rose 1.7×; noise and the stretch set a floor. The local scale ratio was used instead.
- Soft stars, wider tolerances in one pass for all tiles: would change tiles that solve at the sharp tolerances. Kept as a second pass for the tiles that fail, so the earlier tiles stay exactly as they were.
- A local fit over the whole 600-px circle at once: the good part outvoted the meteor's own corner (4 meteors 14–19 px off). Replaced by growth from the meteor outward. A wider start (350 px) placed one meteor 5.7 px off; kept at 250 px.

## Limits and what is not tested

- Blind solve: needs a field wider than about 5° with list stars (Dec ≥ −30°). A picture whose stars are far below about 1000 px per radian (the 1318-px copy of group02, 8.5 px/deg) gets a start but its tiles do not grow: tile size, growth steps and match radii are set in pixels.
- Stitching seams. The PTGui panorama (pano02) has steps of about 20–27 px in its star positions at x ≈ 3640–5000, y ≈ 450–1100, probably seams between frames (seen in the overlay's reference list and confirmed by the add-in's map). A tile polynomial, and the affine local fit at each meteor, are smooth and cannot follow a step. In Cancer near (4430–4530, 820–1080) the trusted map is off by 6–15 px (66, σ¹, σ³, τ Cnc; the add-in's map 0.4–3.3 px). A meteor crossing a seam would be placed with an error of that size on one side.
- Cross-check with the add-in's map of pano02 after the trust fix (2026-12-20, 506 catalogue stars on trusted sky): our map vs the detected star median 0.51 px, p90 1.12, p99 1.89, max 12.4 px (the Cancer seam). The same comparison showed an error of 13–32 px in the add-in's map in Lynx (34, 35, 36 Lyn), where ours is right (0.3–0.6 px).
- Where a panorama is strongly magnified (the top of group02, up to 2.6× the typical scale) the map is good to about 2–3 px, not 1 px: the stars there are soft blobs, and their centres are no better. Meteors there are placed with that accuracy (local fit rms 1.7 px against 0.8 px in the middle). The tolerance factor is capped at 3.
- The detected stars of a soft area are found on the 2× and 4× copies; stars softer than that (more than about 4× magnified) are still missed.
- Since 2026-12-22 the base picture uses a star list of the whole sky (`data/basestars.npz`), at most 400 stars per tile and 200 around a meteor, and at least 40 % of the list stars near a meteor must be found: [star_list_test.md](star_list_test.md). The numbers of step 3 and step 6 above were made with the old list. The lenses and the RAW frames keep the old list.
- Two picked stars: the start needs at least 4 list stars that land within 150 px of a picked star, and a local scale within ×3 of the scale along the line between the two stars. A star at the very edge, low in haze or alone in sparse sky may give no start; then the other star is tried, then the old line start. Tested on 4 pairs in 3 panoramas, not on single frames or crops.
- 5 of 20 reference meteors are left out on the panorama by the strict star check.
- Brightness is relative (median meteor's trail peak white at gain 1, stretch 1), not matched to the base's stars, because the base is already stretched.
- Base reading, tested on files of this PC: 16-bit uncompressed and ZIP TIFFs, layered Photoshop TIFFs (the flattened picture is used), extra channels, PNG. LZW and JPEG-compressed TIFFs need the `imagecodecs` package, installed 2026-12-20 at the user's request (2026.11.11): a 16-bit LZW test file now reads back exactly (before: through Pillow at 8 bits). On a PC without it the Pillow fallback is still used, and the solve log says so.
- Not tested: the solve on a 16-bit base (only reading), a full-size transparent TIFF in Photoshop (a 700 × 700 crop was), the step 2 and 4 buttons on the page (run from the command line), the live view and the quick test on the real 880-meteor results (built only on the test copy; the real results still hold a layer of the old kind and need Build the layer once), a screen with a display scale other than 100 % (the zoom readout counts device pixels).
- Live view: a build takes about 2.4 GB of disk for a 10546 × 6578 base and grows with the number of meteors placed. When the page still has the previous build open at the moment a new build ends, that build's files stay until the next build. Below 100 % the picture is approximate (the display mapping acts on means of 2 × 2 or 4 × 4 pixels); judge faint glows at 100 % or more.
- The brief's "mixed-camera window" (Canon and Sony 12 Dec 22:31–22:35 by their clocks) is not simultaneous: the Canon clock is 54.5 min behind the Sony's.
