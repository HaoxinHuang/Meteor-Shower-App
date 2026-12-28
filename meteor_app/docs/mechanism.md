# How the Meteor App puts a meteor among the stars: a guided tour

*A teaching article about the Meteor App (`meteor_app`). It describes the code of 2026-12-22 (version 1.0); what is new since then is in [version_1_1.md](version_1_1.md), [version_1_2.md](version_1_2.md) and [version_1_3.md](version_1_3.md). Where a document and the code disagree, this text follows the code. Three marks are used for numbers. (docs) means a number taken from `docs/steps_2_6.md`, `docs/star_list_test.md` or `README.md`, not measured again. (real run) means a number read from a log or data file of the test run `Geminid`. (arithmetic) means a calculation from the formulas, not a measurement of the app. Numbers marked (illustrative) are round numbers chosen to show an idea.*

## 0. How to read this article

The app solves one problem. You have many photographs of the night sky, taken by different cameras, with meteors in some of them. You also have one finished picture of the sky, for example a stitched and stretched panorama. You want the meteors drawn into that picture at their true places among the stars. This article explains how the app does that, and why each step works.

You need only a few tools from mathematics: vectors, the dot and cross product, rotation matrices, and least squares. Every other idea is explained when it first appears. A few terms are collected in the glossary at the end.

Each part follows the same plan. **Question** says what the step must answer. **Idea** gives the physical picture. **Derivation** shows the mathematics, step by step. **Worked example** puts numbers in. **In the app** names the code and its thresholds. **Where it can fail** says what to watch for. **Check yourself** gives questions with short answers. If you want only the story, read section 1, then section 10. If you want to learn the method, read in order.

## 1. The big picture

The app answers three questions in a chain.

1. Where is the meteor in its own photograph?
2. Where is that place on the sky, as a direction in space?
3. Where is that direction in the base picture?

The second question is the key. A direction on the sky does not depend on the camera. A star keeps its direction. A meteor, seen from one place, moves along a straight line, so its directions fill a great circle (section 2.4). If the app knows how each camera maps directions to pixels, and how the base picture maps directions to pixels, then the sky is the common language between them.

The mapping comes from the stars. In each photograph the app finds the stars, matches them to a star catalogue, and fits the mapping so that the catalogue stars land on the photographed stars. It does this for every frame, and for the base picture. A meteor is then carried from its frame to the base picture by two translations: pixels to directions, and directions to pixels. The app never guesses. If the stars around a meteor in the base picture do not agree with the catalogue, the meteor is left out.

The flow below follows the menu of the page: 1, 2, 3, 4, 5, 6a, 6b, 6c.

```text
1  Photo folder (RAW and JPEG, any cameras; only read)
        ▼
2  Scan: camera, time and exposure of every picture
        ├─ same camera, same settings, no long gap → one session
        └─ same picture in two folders → searched once
        ▼
3  Search: every frame against its two neighbours (the preview picture)
        ├─ exposure < 0.5 s, twilight, cloudy, or no neighbour → frame not searched
        ├─ streak goes on in the next frames (satellite, aircraft) → rejected
        ├─ same place in many frames (hot pixel, lamp) → rejected
        ├─ few stars around (ground, cloud), or blinking → rejected
        └─ the rest are candidate meteors
        ▼
4  Check by eye: key M, N or U for each candidate
        ├─ N → left out of everything below
        ├─ M, U → used below
        └─ optional: copy the original frames of M and U to <folder>_filter
        ▼
5  Lenses: one lens per camera and focal length, from its own stars
        ├─ star-match test passes → lens kept
        └─ test fails → lens refused, its meteors cannot be placed
        ▼
5  Measure every frame with meteors (RAW data, linear light)
        ├─ frame direction from its stars (named stars, else four-star patterns)
        │      └─ star-match test fails → frame not solved, its meteors skipped
        ├─ finder's ends → RAW pixels → great circle → 50 points on the sky
        └─ light of the meteor, noise, brightness factor of the frame
        ▼
5  Sort: Geminid test, length in degrees, clock offsets, same meteor seen by two cameras
        ▼
6a Base picture → sky coordinates, tile by tile
        ├─ start: four-star patterns (blind)
        │      └─ no start grows → user clicks two stars and names them
        ├─ tiles grow from the start; each is fitted and tested against the picture
        └─ second pass for magnified parts (soft stars)
        ▼
6b Quick test of the glow on the brightest meteors (optional)
        ▼
6c Place every M and U meteor on the base picture
        ├─ sky track → base pixels by the tile map
        │      ├─ not on the solved part of the base → left out
        │      ├─ local star fit fails → left out
        │      └─ not fully inside the picture → left out
        ├─ denoise the trail, make core glow and halo glow
        └─ warp trail, core, halo into base pixels (light kept)
        ▼
6c Live view: choose meteors, strengths, brightness, stretch (no rebuild)
        ▼
6c Export: 16-bit TIFF, black or transparent background, and a list of the meteors
```

The output is one 16-bit TIFF layer of the size of the base picture, and a list of the meteors. The code is ordinary numerical image processing (numpy, scipy). It runs no generative model and no learned model. Section 10 says exactly where a language model (Claude) had a hand before the run.

## 2. Foundations: directions, rotations, lenses and great circles

### 2.1 A direction is a unit vector

**Idea.** The sky is a sphere around the observer. A point on it is a direction, and a direction is a vector of length 1. A star at right ascension $\alpha$ and declination $\delta$ (the sky's longitude and latitude, in rad) has the direction

$$\mathbf v=(\cos\delta\cos\alpha,\ \cos\delta\sin\alpha,\ \sin\delta)$$

The angle between two directions is $\arccos(\mathbf v_1\cdot\mathbf v_2)$. The app uses the equinox J2000 as the fixed frame. A star keeps its direction in this frame (apart from its small proper motion, which the star list already includes to epoch 2025).

**Why unit vectors.** The same star has different pixel positions in different cameras. It has one unit vector. Unit vectors can be rotated with matrices and compared with dot products. Nothing breaks at the poles, as it would with $(\alpha,\delta)$.

### 2.2 A camera is a rotation plus a lens

**Idea.** A photograph is taken with the camera pointing somewhere. Pointing is a rotation. The lens then turns the direction in the camera frame into a position on the sensor. So the camera is two steps: rotate, then project.

Let $\mathbf d$ be a unit vector in the camera frame ($x$ to the right, $y$ down, $z$ along the optical axis). The rotation $K$ takes the sky frame to the camera frame:

$$\mathbf d=K\mathbf v,\qquad K^{\mathsf T}K=I,\qquad K^{-1}=K^{\mathsf T}$$

A rotation has 3 free numbers. The inverse is the transpose, so going from a pixel back to the sky costs nothing. This is why the app can work in both directions.

### 2.3 The lens: from angle to radius

**Question.** A fisheye lens maps the angle $\theta$ from the optical axis to a radius $r$ on the sensor. Which function $r(\theta)$?

**Derivation for the equisolid fisheye.** "Equisolid" means equal solid angle gives equal image area. A cap of half-angle $\theta$ has the solid angle $\Omega=2\pi(1-\cos\theta)$. Its image is a disc of area $\pi r^2$. Equal-area mapping means $\pi r^2=f^2\,\Omega$, where $f$ is the focal length (px). Then

$$r^2=2f^2(1-\cos\theta)=4f^2\sin^2\tfrac\theta2\quad\Longrightarrow\quad r=2f\sin\tfrac\theta2$$

The other lens families follow from other rules: $r=f\tan\theta$ (rectilinear, straight lines stay straight), $r=f\theta$ (equidistant, equal angle gives equal radius), $r=2f\tan\frac\theta2$ (stereographic, small circles stay circles). The app writes $r=f\,g(\theta)$ with $g$ one of

$$g(\theta)=2\sin\tfrac\theta2\ \ (\text{equisolid}),\qquad \tan\theta\ \ (\text{rectilinear}),\qquad \theta\ \ (\text{equidistant}),\qquad 2\tan\tfrac\theta2\ \ (\text{stereographic})$$

A real lens is not exactly one of these. The app adds corrections. The full map from direction to pixel is

$$\theta=\arccos d_z,\qquad \boldsymbol\xi=\rho(\theta)\,\frac{(d_x,\,d_y)}{\sqrt{d_x^2+d_y^2}},\qquad \rho=g(\theta)\bigl(1+k_1u+k_2u^2+k_3u^3\bigr),\quad u=\tfrac14 g^2$$

$$\mathbf p=\mathbf c+f\,\bigl[\boldsymbol\xi+\boldsymbol\delta(\boldsymbol\xi)\bigr],\qquad \boldsymbol\delta=\bigl(2p_1\xi_x\xi_y+p_2(\xi^2+2\xi_x^2),\ \ p_1(\xi^2+2\xi_y^2)+2p_2\xi_x\xi_y\bigr)$$

$\boldsymbol\xi$ is a dimensionless position in the image plane. $\mathbf c$ is the optical centre (px). $\mathbf p$ is the pixel position (px). $k_{1,2,3}$ are the radial terms. They bend the radius smoothly: they are zero for an ideal lens. $p_{1,2}$ are the decentring terms. They shift the image a little when the lens is not centred on the sensor. Together the lens has 8 free numbers: $f$, $c_x$, $c_y$, $k_1$, $k_2$, $k_3$, $p_1$, $p_2$.

**Worked example (arithmetic).** The Olympus 8 mm lens was fitted as equisolid with $f\approx2399$ px (real run). At $\theta=10^\circ$ the radius is $2f\sin5^\circ=418$ px. At $45^\circ$ it is 1836 px. At $90^\circ$ it is 3393 px. Near the centre one degree is $f\pi/180=41.9$ px. At $90^\circ$ the scale along the radius is $f\cos45^\circ=29.6$ px/deg, and the scale around the circle is $r/\sin\theta=59.2$ px/deg. The two scales multiply to $f^2$ at every angle: that is what equal-area means. It also means that, 90° from the axis, shapes are stretched along the circle by a factor of 2 compared with the radial direction.

### 2.4 A straight meteor path is a great circle

**Idea.** A great circle is the intersection of the sphere with a plane through its centre. The equator is one. The claim is that directions to the points of a straight path fill a great circle.

**Derivation.** Put the camera at the origin. A meteor moves on a straight line $\mathbf X(\tau)=\mathbf X_0+\tau\mathbf u$, with $\tau$ the time (s) and $\mathbf u$ its velocity (m/s). The direction to it is $\mathbf v(\tau)=\mathbf X(\tau)/\lVert\mathbf X(\tau)\rVert$. Every $\mathbf X(\tau)$ is a combination of $\mathbf X_0$ and $\mathbf u$, so all of them lie in one plane through the origin. The normal of this plane is $\mathbf n\propto\mathbf X_0\times\mathbf u$. Then

$$\mathbf v(\tau)\cdot\mathbf n=0\quad\text{for every }\tau$$

All $\mathbf v(\tau)$ lie on the plane, and on the unit sphere. That is a great circle. As $\tau\to\pm\infty$, $\mathbf v\to\pm\mathbf u/\lVert\mathbf u\rVert$. The two limiting directions are $\pm\mathbf u/\lVert\mathbf u\rVert$: along the motion and against it. We will use this in section 6.

**Check yourself.** (1) Why does the app use unit vectors and not $(\alpha,\delta)$? Answer: rotations and dot products work directly, with no singularity at the poles. (2) If the camera moves a little during the flight of a meteor, is the path still a great circle? Answer: no, only approximately. For a camera fixed on a tripod, and a meteor lasting a fraction of a second, the error is small (section 11, limit 5).

## 3. Part A: finding candidate meteors (page 3 and page 4)

**Question.** Which streaks in the photographs are meteors?

**Idea.** A meteor appears in one frame only. A star appears in every frame, and shifts by a few pixels from frame to frame, because the sky turns. So a streak that has no counterpart in the neighbouring frames, after allowing for the star shift, is a candidate. The finder reads the JPEG preview inside each RAW file (long side at least 1500 px), or the JPEG file itself, reduced so that the long side stays at least 2000 px. A working pixel (px_w) is a pixel of that reduced copy.

### 3.1 How far do stars move?

**Derivation.** The Earth turns by $\Omega=7.29\times10^{-5}$ rad/s. A star near the celestial equator moves on the sky by $\Omega\,t$ in a time $t$. At the centre of a lens of focal length $f$ (px), one radian is $f$ px. So the star speed at the image centre is at most

$$v\le\Omega f\cos\delta\quad(\text{px/s})$$

with $\delta$ the declination of the field centre.

**Worked example (arithmetic).** For $f=2399$ px, $v=0.175$ px/s for a field on the equator. Take a gap of $\Delta t=10$ s to the neighbour and an exposure $t_{\rm exp}=5$ s (illustrative). Between the middles of the two exposures the star moves $0.175\times15=2.6$ px. On a copy reduced 2 times the speed is 0.0875 px_w/s and the shift is 1.3 px_w.

### 3.2 The difference image

**Idea.** For each pixel, take the brightness in frame $i$ and subtract the brightest value of the neighbours in a small window. The window is large enough to hold the star shift. A star in frame $i$ is also in the window of the neighbour, so it cancels. A meteor does not cancel. It stays as a positive streak.

$$R_i(\mathbf x)=(G\,L_i)(\mathbf x)-\max_{\lVert\mathbf y-\mathbf x\rVert_\infty\le d}\ \max\bigl[(G\,L_{i-1})(\mathbf y),\ (G\,L_{i+1})(\mathbf y)\bigr]$$

$L_i$ is the linear light of frame $i$. $G$ is a Gaussian smoothing of width 0.7 px_w. $\mathbf x$ is a pixel position (px_w). The window half-width is

$$d=\lceil v(\Delta t+t_{\rm exp})\rceil+1\quad(\text{px}_w)$$

with $v$ the star speed measured from the frames themselves (px_w/s, by phase correlation in tiles), $\Delta t$ the larger gap to a neighbour (s) and $t_{\rm exp}$ the exposure (s). In the example above $d=\lceil1.31\rceil+1=3$ px_w (arithmetic).

**Why linear light.** A photograph file stores brightness with the sRGB curve, which is roughly a power law. Differences and sums of light only make sense on linear values. The finder undoes the curve first, and then takes the mean of red, green and blue. The mid value 0.5 of the file means only 0.214 of the light (arithmetic). A subtraction done on file values would give wrong results.

**Why the maximum of the neighbours.** The maximum is a safe choice. If a star is in the window of either neighbour, it is subtracted. The price is that a faint meteor that crosses a bright part in a neighbour frame is also removed.

### 3.3 Is a group of bright pixels a streak?

Pixels with $R_i/\sigma>3$ are grouped. $\sigma$ is the noise level, estimated from the difference of two frames. A group is a streak if it has at least 5 pixels, a length of at least 12.5 px_w, and a length/width ratio of at least 5. Length and width come from the covariance of the pixel positions, weighted by light. A group of light has a $2\times2$ covariance matrix with eigenvalues $e_1\ge e_0$. For a uniform bar of length $L$ along one axis, the variance along that axis is

$$\frac1L\int_{-L/2}^{L/2}x^2\,dx=\frac{L^2}{12}$$

So $L=\sqrt{12\,e_1}$. The width is $\sqrt{12\,e_0}$ in the same way. This is the origin of the factor 12 in `mf/streaks.py`: `length, width = sqrt(12·e₁), sqrt(12·e₀)`.

### 3.4 Rejecting streaks that are not meteors

A streak gets the first label that applies. **Static:** the same place and direction in at least 2 other frames within ±50 frames (hot pixel, lamp). **Moving:** a streak on the same line in frame $i\pm1$ or $i\pm2$, at 0.5 to 2 times the distance that a constant angular speed predicts (satellite, aircraft). A meteor lasts a fraction of a second. A satellite crosses the sky in minutes and shows in several frames. **Ground/cloud:** star density around the streak below 0.3 of the frame mean. **Moving (faint):** a faint trail on the same line in a neighbour frame. **Blinking lights:** at least 6 flashes, or at least 3 flashes and a red-share spread of at least 0.06 (an aircraft strobe).

Frames with an exposure under 0.5 s, a bright sky (twilight), few stars (cloud) or no neighbour are not searched at all.

### 3.5 Your verdicts (page 4)

Each candidate gets a strip of three crops: frame before, frame, frame after. You press M (meteor), N (not a meteor) or U (unsure). There is no equation. The verdicts are stored in `app/review.json` under the key `file|x0|y0|x1|y1`, which stays the same when the search is run again. `meteors.csv` gets `keep = no` for N and `keep = yes` for the others. Every later stage uses M and U only.

**In the app.** `finder_job.py` wraps the finder in `meteor_finder` unchanged, except that it groups frames by camera body, searches a picture in two folders once and writes `app/candidates.json`. The finder: `mf/streaks.py` (`difference`, `find`), `mf/filters.py` (`join`, `label_geometry`, `decide_pixel`), `find_meteors.run`. The verdicts: `verdicts.py` (`set_verdict`, `write_meteors`), `strips.py`, `app.py` (`/api/verdict`), `compose_job.chosen_candidates`.

**Where it can fail.** The search reads the camera's preview, not the RAW data. On one card the preview search found 174 of 183 checked meteors, the RAW data 107. A faint satellite flash cannot be told from a faint meteor. The finder says so itself (`find_meteors.py`, `write_summary`). On the Olympus card 1419 candidates gave 685 real ones, so the check by eye is needed. The tolerances were set on the 8 mm Olympus lens. The Sony, star trackers, telephoto lenses and moonlit skies are untested (`README.md`).

**Check yourself.** (1) A bright star is in frame $i$ but 5 px away from its position in frame $i-1$, and the window $d$ is 3 px. What happens? Answer: it is not cancelled, so it shows as a false streak or a false spot. This is why $d$ must follow the real star speed. (2) Why must the subtraction use linear light? Answer: the sRGB curve is nonlinear, so differences of file values are not differences of light.

## 4. Part B: where is each frame looking? (page 5, lenses)

**Question.** For every frame, find the rotation $K$ that says where the camera points. For every camera, find its lens.

**Idea.** Take the stars that are bright enough to see. Predict where each catalogue star should fall in the picture, for a guess of the lens and of $K$. Compare with the detected stars. Change the guess until the two agree. This is a least-squares fit. Because the same glass is used in many frames, the lens is fitted from several frames together, and the distortion is shared.

### 4.1 The fit

For frame $j$, let $\mathbf P_{nj}$ be the detected star (px) matched to list star $n$, with direction $\mathbf v_n$. Let $\Pi$ be the map of section 2.3. The frames of one group are fitted together:

$$\min_{K_j,\,f_j,\,\mathbf c_j,\,k_{1..3},\,p_{1,2}}\ \sum_j\sum_n\varrho\Bigl(\lVert\mathbf P_{nj}-\Pi(K_j\mathbf v_n;\,f_j,\mathbf c_j,k_{1..3},p_{1,2})\rVert^2\Bigr)$$

The distortion $k,p$ is shared, because it belongs to the glass. $f_j$, $\mathbf c_j$ and $K_j$ belong to each frame. The loss $\varrho$ is "soft-L1" (`least_squares(..., loss="soft_l1", f_scale=1.0)` in `skygeom.py`). For a residual of less than about 1 px it acts like a square, so small errors are treated by ordinary least squares. For a large residual it grows only like the absolute value. A wrong match, such as a hot pixel taken for a star, therefore pulls the fit much less than it would with a square. The scale of 1 px is the point where the change happens.

A fit needs a start. The app first tries a blind start. It compares triangles of the brightest detected stars with triangles of 173 named stars, and needs at least 6 votes. The fit then runs from 13 focal lengths within ±6 % of the blind one, and the start with the best star-match score (section 4.2) wins. A meteor frame uses the group's lens with a tie of 0.3 % on $f$ and 8 px on the centre, so that only $K_j$ and small changes are free. If the named stars give no passing solution, four-star patterns (section 7.3) give the start. The fits use the dense list `data/refstars.npz`: 12,924 stars, made once by `refstars.py` from 8 solved Olympus frames.

**Worked example (real run).** The Olympus E-M1 Mark III lens, 8 mm, was fitted as equisolid with $f$ between 2398.6 and 2399.1 px. The fit residual was 0.54–0.66 px over 37,671 star pairs in 6 frames, and 0.76–0.94 px for stars that were left out of the fit.

### 4.2 Why a small residual is not proof

**Question.** The fit gives a residual of 1 px. Is the solution right?

**Idea.** Not necessarily. The fit chooses which pairs to use. A wrong lens can be bent to fit accidental pairs, and the residual is small because only pairs closer than the search radius count. This happened on 21 December to three cameras (Canon R6, Sony A7C II, Nikon Z 7 II; docs). The cure is a control experiment, as in any measurement: ask a question that the fit did not optimise, and compare with a case where the answer must be "no".

**Derivation of the control.** Take the $N=400$ brightest list stars that fall inside the picture. Let $\mathbf q_n$ be their predicted positions (px). Count how many have a detected star within $r=4$ px:

$$s_{\rm sky}=\frac1N\sum_{n=1}^{N}\Bigl[\min_i\lVert\mathbf q_n-\mathbf P_i\rVert<r\Bigr],\qquad N=400,\quad r=4\ \mathrm{px}$$

The bracket is 1 if true and 0 if false. $s_{\rm pic}$ is the same share the other way round: of the 200 brightest detected stars, how many have a list star within 4 px. The two shares fail in different ways. Cloud hides stars and lowers the first. A lamp adds fake stars and lowers the second. The chance level $c$ is the same share for predictions moved by ±60 px in $x$ and $y$. Moving the prediction destroys the match for a right solution, but leaves the star density unchanged. So $c$ is what the same solution would score by luck.

A solution passes if $s\ge0.45$ and $s\ge5c$, for the sky share or the picture share. The score is $\max(s_{\rm sky},s_{\rm pic})-c$. A frame is accepted if it passes, has at least 12 matched pairs and a robust rms below 2.5 px. A lens is accepted if the median score of its frames is at least 0.5. Evidence (docs): right solutions scored 0.54–0.99 and wrong ones 0.02–0.37 on 813 frames of 8 cameras.

**Worked example (illustrative).** Suppose a frame has 3000 detected stars on 24 million pixels. The chance that one random point has a star within 4 px is about $3000\pi\,16/2.4\times10^7=0.6\,\%$ (arithmetic). Real chance levels are higher, because stars cluster and the Milky Way is dense, which is why $c$ is measured and not computed. A true match scores near 1, and a false one near $c$.

**In the app.** `skygeom.py` (`Lens`, `blind`, `find_lens`, `fit_group`, `solve_frame`, `proof`, `proof_score`), `compose_job.py` (`lenses`, `_measure_frame`, `LENS_MIN`), `refstars.py`.

**Where it can fail.** A lens that is wrong only near the picture edge can pass the test. The old Z 8 lens passed at 86 % with 20 px error at the edge (docs). The Olympus lens of August and of December differ by 0.29 px (θ < 30°) to 1.77 px (75–85°, up to 3.3 px). It is not resolved which is closer to the truth (`docs/steps_2_6.md`). The star list of the lenses is the app's own. `refstars.npz` holds about half of the stars to V 6.5 above Dec −30°, almost none between RA 12 h and 20 h or far south (`docs/star_list_test.md`). When 22 frames were solved with the HYG list instead, the meteors moved by 0.003–0.038°, at most about 2 px at 57 px/deg (docs).

**Check yourself.** (1) Why is the sky share not simply "the fit residual"? Answer: the residual uses only the pairs the fit chose. The share asks about all bright stars, and has a control. (2) Why shift by 60 px and not by 1 px? Answer: a 1 px shift still matches many stars. The shift must be larger than the match radius and smaller than the picture.

## 5. Part C: measuring a meteor as an arc (page 5, measure)

**Question.** Given the two ends of a streak, find its great circle and the light it carried.

**Idea.** The two ends are two directions in the camera frame. Together with the camera centre they define a plane, and the plane defines the circle (section 2.4).

### 5.1 The great circle from two ends

Let $\mathbf d_1,\mathbf d_2$ be the unit directions of the two ends. Set

$$\mathbf n=\frac{\mathbf d_1\times\mathbf d_2}{\lVert\mathbf d_1\times\mathbf d_2\rVert},\qquad \mathbf e_1=\mathbf d_1,\qquad \mathbf e_2=\mathbf n\times\mathbf e_1$$

These three vectors are orthonormal. A point at angle $s$ along the track and $t$ across it (rad) is

$$\mathbf d(s,t)=\cos t\,\bigl(\cos s\,\mathbf e_1+\sin s\,\mathbf e_2\bigr)+\sin t\,\mathbf n,\qquad \mathbf v=K^{\mathsf T}\mathbf d$$

With $t=0$ the point stays on the circle. With $t\ne0$ it is $t$ rad to the side. The app samples 50 points along the track and turns them into sky directions with $K^{\mathsf T}$. The arc length is $\ell=\arccos(\mathbf v_1\cdot\mathbf v_{50})$ (deg).

**Worked example (arithmetic).** Let $\mathbf d_1=(1,0,0)$ and $\mathbf d_2=(\cos30^\circ,\sin30^\circ,0)$. Then $\mathbf n=(0,0,1)$ and $\mathbf e_2=\mathbf n\times\mathbf e_1=(0,1,0)$. The track is $\mathbf d(s,0)=(\cos s,\sin s,0)$ for $s$ from 0 to 30°. The arc length is 30°, as it should be.

### 5.2 From the preview to the RAW data

The finder found the ends on the reduced preview. The app wants the RAW data, which is linear and has no processing. A cubic polynomial fitted to star pairs maps the preview to the RAW picture. A line search then tries straight lines within ±30 px of the mapped ends, and keeps the one with the best mean light. Blocks of 16 px along the track, with signal-to-noise above 5, give the across-track centre of light. A straight line through these centres corrects the great circle (8 passes). If fewer than 3 blocks pass, the coarse line is kept. The cut-out is (RAW light − local background) × a window across the track × ramps at both ends. Stars on the streak are replaced by the running median along it. The light $M$ is the sum over the cut-out and the three colours (linear RAW units).

**In the app.** `compose_job.py` (`_measure_frame`, `fit_preview_map`, `coarse_align`, `refine_track`, `extract_streak`), `meteor_registration/meteor.py` (`Track`).

**Where it can fail.** The Earth's rotation during the exposure is not modelled. The frame's direction is fitted to star images that trail over the exposure, and the meteor happens at an unknown moment of it. The shift can be up to half the sky motion, $\tfrac12\Omega\,t_{\rm exp}\cos\delta$. For 5 s at the equator this is 0.010°, about 0.6 px at 57 px/deg (arithmetic). It is my estimate. I found no test of it in the docs. The constant `OMEGA` is defined in `skygeom.py:36` and is not used anywhere in the app. Atmospheric refraction is not modelled either: below about 10° altitude the error is a few px.

**Check yourself.** (1) Why must $\mathbf e_2=\mathbf n\times\mathbf e_1$ and not $\mathbf e_1\times\mathbf n$? Answer: either gives a valid frame, with the direction of $s$ reversed. The sign only decides which end is the start. (2) Why the RAW data and not the preview for the light? Answer: the preview has been stretched and clipped by the camera, so its brightness is not proportional to light.

## 6. Part D: sorting (page 5, sort)

**Question.** Which meteors belong to the shower, how long are they, and which are the same meteor seen by two cameras?

### 6.1 Why shower meteors point to a radiant

**Derivation.** Meteors of one shower travel on parallel lines in space, because the source is very far away. From section 2.4, the great circle of each meteor contains the direction $\mathbf u/\lVert\mathbf u\rVert$ of the common velocity. Its opposite is the **radiant**: the point of the sky they seem to come from. It is a vanishing point, like the point where parallel rails meet in a photograph. Let $\mathbf r$ be the unit vector of the radiant. For a meteor with circle normal $\mathbf n$:

$$\mathbf n\cdot\mathbf r=0$$

A real meteor is measured with an error, so the app accepts a small angle:

$$\delta=\arcsin\lvert\mathbf n\cdot\mathbf r(t)\rvert\le3^\circ,\qquad \text{and the radiant's projection on the circle is not between the two ends}$$

The second condition says that the meteor moves away from the radiant, so the radiant is not inside the arc. A picture does not show the direction of motion. So the radiant is accepted on either side of the arc, at any distance. The Geminid radiant has right ascension $112^\circ+1^\circ\times(\text{days since 2026-12-14})$ and declination $+32.5^\circ$. It drifts about one degree per day, because the Earth moves along its orbit (arithmetic: on 20 Dec the right ascension is 118°).

**How often does chance pass this test?** For a meteor with a random orientation, $\mathbf n$ is uniform on the sphere, and $\mathbf n\cdot\mathbf r$ is uniform on $[-1,1]$ (Archimedes' theorem). So $P(\lvert\mathbf n\cdot\mathbf r\rvert\le\sin3^\circ)=\sin3^\circ=5.2\,\%$ (arithmetic). Some sporadic meteors will pass. This is my estimate, not a measurement.

### 6.2 Clock offsets and duplicates

Two cameras that see one meteor give the same great circle, but their clocks may differ. Two meteors are taken as the same if their normals differ by at most 1° and their arcs overlap or lie within 0.5°. For two camera bodies, the time differences of such pairs within ±180 min are put in 30 s bins. The clock offset is the median of the pairs near the fullest bin (at least 3 pairs). The offsets are chained to the body with most meteors. Two views are then one meteor if

$$\lvert (t_A-o_A)-(t_B-o_B)\rvert\le T_A+T_B+60\ \mathrm{s}$$

with $t$ the frame time, $o$ the clock offset of its body and $T$ the exposure (all s). The tolerance is the two exposures plus 60 s. My reading of the reason is that a flash can fall anywhere inside either exposure, and that the 60 s leaves room for the error of the offset. The code states the rule, not the reason. Since 28 Dec 2026 two views at the same time are also one meteor if the shorter trail lies within 0.2° of the longer one's great circle and at least half of it beside the longer one (`_beside`; reason and tests in `version_1_3_2.md`, part C). The clock offsets do not use this. Of each group one view is marked best: not cut by the frame edge, then the longest arc, then the brightest. A camera body here is the top folder of the frame. A body with no common meteor keeps offset 0.

**Why a histogram.** Every true pair gives nearly the same offset, say $-3266$ s. Every false pair gives a random one. In the histogram the true pairs pile up in one bin, and the false ones spread over all bins. The median of the pairs near the peak is a robust estimate.

**Worked example (real run, `job_select.log`).** The offsets of the last selection were: Sony +44 s (28 pairs), Canon `cannon_1` −3266 s (17 pairs), Nikon Z 8 −3648 s (8 pairs), a fifth camera (20 mm) −3714 s (8 pairs). The three large offsets are 54 to 62 minutes (arithmetic). A likely cause is a clock set to another time zone, but the app does not know the cause. Earlier selections of the same run show how the estimate firms up as more meteors are checked: the Canon offset was −3268 s from 6 pairs and −3266 s from 17. The selection found 881 meteors, 537 of them Geminids, 62 duplicate groups, and kept 815 views (482 Geminids).

**In the app.** `compose_job.py` (`radiant_test`, `_same_meteor`, `select`, `pick`).

**Where it can fail.** The search tells cameras apart by model. The sorting uses the top folder. Two bodies of one model in one folder, or one body in two top folders, break the clock offsets. The log lists bodies with no common meteor ("+0 s (0 pairs)", `runs/Geminid/compose/job_select.log`; `compose_job.body_of`).

**Check yourself.** (1) Why does a shower meteor have $\mathbf n\cdot\mathbf r\approx0$? Answer: its great circle passes through the radiant, which is a point of that circle's plane. (2) Why not use only the nearest frame in time to find duplicates? Answer: the clocks of the cameras differ by up to an hour, so the nearest frame in time may be the wrong one.

## 7. Part E: the sky solution of the base picture (page 6a)

**Question.** For every pixel of the base picture, which direction of the sky is it?

**Idea.** The base picture may be a panorama, a crop, or a mosaic. Its projection is unknown, and it may have been stretched and warped. So the app does not assume a projection. It cuts the picture into tiles of about 16°. In each tile the map from pixel to sky is a low-degree polynomial fitted to the stars of that tile. Over 16° any smooth map is well approximated by a polynomial of degree 1 to 3.

### 7.1 Pixel to sky, in a tile

First pick a tangent plane. Let $\mathbf c$ be the direction of the tile centre, and $\mathbf e_1,\mathbf e_2$ two unit vectors that are perpendicular to it and to each other. The stereographic plane coordinate of a direction $\mathbf v$ is

$$\mathbf g(\mathbf v)=\frac{2\,(\mathbf v\cdot\mathbf e_1,\ \mathbf v\cdot\mathbf e_2)}{1+\mathbf v\cdot\mathbf c}$$

**Derivation.** Project from the point $-\mathbf c$ on the sphere, through $\mathbf v$, onto the plane $\mathbf x\cdot\mathbf c=1$. The line is $\mathbf x=-\mathbf c+t(\mathbf v+\mathbf c)$. It reaches the plane when $-1+t(1+\mathbf v\cdot\mathbf c)=1$, so $t=2/(1+\mathbf v\cdot\mathbf c)$. The part of $\mathbf x$ across $\mathbf c$ is $t$ times the part of $\mathbf v$ across $\mathbf c$, which gives the formula. For an angle $\theta$ from the centre, the length of $\mathbf g$ is $2\sin\theta/(1+\cos\theta)=2\tan\frac\theta2$. This is the stereographic lens of section 2.3 again. It keeps the shape of small circles, and it is finite everywhere except at the antipode of $\mathbf c$, which is far outside a 16° tile.

In the tile, the pixel position $\mathbf p$ goes to the plane coordinate by a polynomial:

$$\mathbf u=\frac{\mathbf p-\mathbf p_c}{S},\qquad \mathbf g=C^{\mathsf T}\mathbf t_m(\mathbf u)$$

$\mathbf p_c$ is the centre of the tile's box and $S$ half the box side (px). $\mathbf u$ is the scaled position, with size about 1, so that the monomials are well conditioned. $\mathbf t_m$ holds the monomials of $\mathbf u$ up to degree $m$ and $C$ the coefficients. Each output coordinate has $(m+1)(m+2)/2$ terms: 3, 6 or 10 for $m=1,2,3$. The app uses $m=1,2,3$ for fewer than 30, 30–79, 80 or more matched stars. Each star gives one equation for each of the two plane coordinates. With 30 stars and $m=2$ that is 5 equations per coefficient, and with 80 stars and $m=3$ it is 8 (arithmetic). The coefficients $C$ are found by linear least squares, which is one matrix solve.

**Why pixel to sky, and not sky to pixel.** Pixel to sky is smooth for every usual projection, also where sky to pixel is not. A cylindrical panorama near its pole is the example: many pixels along the top edge map to nearly one direction. To go from sky to pixel, the app inverts the polynomial by Newton steps. Between tile centres the maps of up to four tiles are blended with tent weights times a trust factor, so that no seam is visible.

The star list is `data/basestars.npz`: HYG 4.0 (David Nash, CC BY-SA 4.0), 82,790 stars to magnitude V 9. The 400 brightest are used in a tile and 200 around a meteor. The cap protects against accidental fits: with too many faint stars, any wrong map finds some match.

### 7.2 Is the tile right? Hold-out and trust

A polynomial with many terms can fit any set of points. So a small residual again proves little. The app uses two guards. First, every 5th star is left out of the fit, and the tile is accepted only if the hold-out rms is at most 2 px (the fit rms at most 1.8 px, at least 30 matched stars, and agreement with the tile it was predicted from over their overlap). The hold-out rms measures prediction, not memory. Second, **trust** is tested against the picture, not against the fit. A tile has 8 × 8 cells. A cell is trusted if at least 2 bright list stars are predicted there, at least 2 land within 1.5 px of a detected star, and the share is at least max(0.5, 3 × chance + 0.1). Where the picture is magnified, a second pass multiplies the limits by a factor $\tau$ between 1 and 3.

**Worked example (real run).** The base `F:\pano_geminids.tif` was cut into tiles of 1344 px, from a local scale of 82.3 px/deg: $1344/82.3=16.3^\circ$ (arithmetic). 94 of 255 tiles were solved. The fit rms had a median of 0.33 px and the hold-out rms 0.40 px (real run, `job_base.log`).

### 7.3 The blind start: four-star patterns

**Question.** The base picture has no header. How can the app know where on the sky it is?

**Idea.** Pick four stars $A,B,C,D$ in the picture. They have a shape. Look for the same shape among catalogue stars. The shape must not depend on the unknown position, rotation or scale of the picture.

**Derivation.** Write the pixel positions as complex numbers $z$. A move, turn and scale is $z\mapsto az+b$, with $a$ a complex number (its size is the scale, its angle is the turn). Map $A$ to 0 and $B$ to $1+i$:

$$c'=\frac{(z_C-z_A)(1+i)}{z_B-z_A},\qquad d'=\frac{(z_D-z_A)(1+i)}{z_B-z_A},\qquad \mathbf h=(\mathrm{Re}\,c',\mathrm{Im}\,c',\mathrm{Re}\,d',\mathrm{Im}\,d')$$

If every $z$ is replaced by $az+b$, then $z_C-z_A\to a(z_C-z_A)$ and $z_B-z_A\to a(z_B-z_A)$. The factor $a$ cancels in the ratio. So $\mathbf h$ does not change under a move, turn or scale. It is a fingerprint of the four-star shape.

**Worked example (arithmetic).** Take $z_A=0$, $z_B=2$, $z_C=1+i$, $z_D=0.5+2i$. Then $c'=i$ and $d'=-0.75+1.25i$. Now move, turn and scale with $a=3i$, $b=5-2i$. The ratios give the same $c'$ and $d'$.

The app builds an index of these codes for the catalogue stars to V 7.1 (17,101 stars). It computes the code for four-star groups of the picture, and looks them up. A match is grown outward with conformal models, then a real quadratic. It passes if at least 35 % of the predicted list stars are found, and at least 3 × the number expected by chance plus the number of parameters. If no start grows, the app asks for help: you click **two stars by hand** and name them. A local map is then found at one of them.

**In the app.** `basemap.py` (`base_stars_blocks`, `Tile`, `fit_tile`, `trust_cells`, `solve`, `click_start`), `patterns.py` (`build_index`, `find_seeds`, `_grow`), `starpick.py` (`snap`), `compose_job.base`.

**Where it can fail.** Where the base has no usable stars, no meteor is placed. Seams of a stitched panorama (steps of 20–27 px) cannot be followed by smooth tiles. Where a panorama is magnified up to 2.6 times, its stars are soft and the map is good to about 2–3 px, not 1 px. On a base of 14 px/deg, 10 of 472 meteors lay more than 5 px from their place in the full picture, at most 13 px. A field narrower than about 5° cannot be solved blind (`docs/steps_2_6.md`, `docs/star_list_test.md`, `README.md`).

**Check yourself.** (1) Why is the code unchanged by a turn? Answer: a turn multiplies every $z$ by a complex number of size 1. The ratio of two differences does not change. (2) Why leave every 5th star out? Answer: to test prediction. A fit with many coefficients can memorise the points it sees.

## 8. Part F: carrying a meteor to the base picture (page 6c)

**Question.** Draw the meteor of frame $j$ into the base picture so that it lies in the right place among the stars, and carries the right light.

### 8.1 The path of a pixel

The 50 sky points of the meteor go through the tile map to base pixels $\mathbf q$ (px). A tile map is fitted to the stars of a whole tile (fit rms 0.33 px in the real run, section 7.2). Near one meteor it can still be a little off, for example near a seam, so the app adds a local correction. It fits an affine map to the base's stars around the meteor, starting at the meteor and growing outward (250, 350, 450, 600 px):

$$\mathbf p_{\rm base}=\mathbf q+\mathbf a+A\,(\mathbf q-\mathbf q_0)$$

$\mathbf q_0$ is the meteor's centre (px), $\mathbf a$ a shift (px), $A$ a dimensionless $2\times2$ matrix. A corner where the tile map is a little off is thereby corrected for this one meteor.

### 8.2 Warping with the light kept

The cut-out is a small picture around the meteor in camera pixels. To draw it in the base, the app runs backwards. For each base pixel $\mathbf p$ it finds the camera pixel $\mathbf s$ it came from: inverse local fit, tile map to $\mathbf v$, $K$ to $\mathbf d$, lens to $\mathbf s$. Then it reads the cut-out at $\mathbf s$. The value is multiplied by the area ratio:

$$I_{\rm base}(\mathbf p)=I_{\rm cut}\bigl(\mathbf s(\mathbf p)\bigr)\ \Bigl\lvert\det\frac{\partial\mathbf s}{\partial\mathbf p}\Bigr\rvert$$

**Derivation.** $I$ is light per pixel. The light in a small patch is $I\,dA$. The same patch has the area $dA_{\rm cut}$ in camera pixels and $dA_{\rm base}$ in base pixels, and $dA_{\rm cut}=\lvert\det\partial\mathbf s/\partial\mathbf p\rvert\,dA_{\rm base}$. Light is conserved if $I_{\rm base}\,dA_{\rm base}=I_{\rm cut}\,dA_{\rm cut}$. Dividing gives the formula. Without the factor, a meteor drawn into a finer base would look too bright: each base pixel would carry the light of a whole camera pixel, and one camera pixel covers several base pixels.

**Worked example (arithmetic).** Suppose the base has 82.3 px/deg and the camera centre has 41.9 px/deg (equisolid, section 2.3). One base pixel then covers $(41.9/82.3)^2=0.26$ camera pixels. So $I_{\rm base}=0.26\,I_{\rm cut}$, and one camera pixel spreads over 3.9 base pixels. The total light is the same.

### 8.3 Leave out, never force

A meteor is left out in three cases. (1) Its track is not on the solved part of the base. (2) The local star fit fails: fewer than 25 matched stars in the circle (8 in the first 250 px), rms above 1.6 px, fewer than 4 matched stars within 250 px of a point of the track, or fewer than max(0.4, 3 × chance + 0.1) of the list stars near the track found within 2 px. (3) The track is not fully inside the picture.

**Worked example (real run).** On `F:\pano_geminids.tif` (94 of 255 tiles solved) 435 of 881 meteors were placed: 230 were not on the solved part and 216 failed the star fit (`job_layer.log`, 22 Dec 15:48). The local fits had a median of 134 stars and 0.40 px. This is the app doing what it should. A meteor in a part of the picture without usable stars cannot be placed with confidence, and the app says so by leaving it out.

**In the app.** `meteorstate.py` (`trail_state`, `glow_block`, `source_coords`), `basemap.local_fit`, `compose_job._layer_meteor`.

**Check yourself.** (1) A meteor is drawn into a base twice as fine as the camera. What factor does the area ratio give? Answer: $1/4$ (each base pixel covers a quarter of a camera pixel). (2) Why a local fit and not simply more tiles? Answer: a tile is accepted on average over 16°. A meteor needs the error to be small in the few hundred pixels around it.

## 9. Part G: brightness, glow, display and export (pages 6b and 6c)

### 9.1 One light unit for all cameras

**Question.** A Sony at ISO 3200 and a Canon at ISO 6400 record the same meteor with different numbers. How can they be put on one scale?

**Idea.** Use the stars. A star of known brightness $L_\star$ (in the dense star list, reference units) gives a flux $F_\star$ (linear RAW units) in an exposure $t_{\rm exp}$. A star's flux grows with the exposure time, so $F_\star=k\,t_{\rm exp}\,L_\star$. The factor $k$ contains the camera, the ISO and the transparency of the sky. Estimate it from many stars:

$$k=\operatorname*{median}_{\star}\ \frac{F_\star}{t_{\rm exp}\,L_\star}$$

A meteor is shorter than the exposure, so its recorded light $M$ (RAW units) does not grow with the exposure time. The light in reference units times seconds is therefore

$$E=\frac{M}{k},\qquad \lambda=\frac{E}{\ell}$$

$\lambda$ is $E$ per degree of arc. The page's brightness filter and the glow size law use $\lambda$. The median over stars protects the factor against a few wrong matches.

### 9.2 Trail, core glow and halo glow

**Idea.** The raw trail is noisy. Step 1 smooths it along its own direction only, so that the profile across the trail is kept. Step 2 suppresses light below the noise. This gives the trail $T=L_2$. A soft glow is then added, like the glow of a bright star in a finished sky picture. It has a narrow Gaussian core and a wide Moffat halo, strongest in the middle of the trail and zero at both ends. These constants were chosen by eye. The glow is computed from the meteor's own light.

$$L_1(\mathbf x)=\sum_{m=-9}^{9}g_m\,L(\mathbf x+m\boldsymbol\tau),\ \ g_m\propto e^{-m^2/2\sigma_a^2},\qquad L_2=L_1\,\frac{Y_1^2}{Y_1^2+(k_g\,\sigma')^2}$$

$$T=L_2,\qquad C=S\bigl[w(u)\,g_c\,G_{s_c}*L_2\bigr],\qquad H=S\bigl[w(u)\,g_h\,M_{a_h}*L_2\bigr],\qquad w(u)=\sin^2(\pi u)$$

$L$ is the meteor's light in reference units (three colours). $\boldsymbol\tau$ is the unit tangent of the trail. $\sigma_a=3$ px is the smoothing length along the trail. $Y_1$ is the luminance of $L_1$, $k_g=2$, and $\sigma'=0.65\,\sigma_n$ with $\sigma_n$ the noise of the cut-out. The factor $Y_1^2/(Y_1^2+(k_g\sigma')^2)$ is near 1 where the light is well above the noise and near 0 where it is below. It is a soft gate. $u\in[0,1]$ is the position along the trail. The window $w(u)=\sin^2(\pi u)$ is 0 at both ends and 1 in the middle.

$G_s$ is a Gaussian of width $s$. It falls off very fast. $M_a(r)\propto(1+r^2/a^2)^{-2}\cos^2(\pi r/16a)$ is a tapered Moffat kernel of reach $8a$. For $r\gg a$ it falls like $r^{-4}$, which is a slow power law. Real star images, and the scattered light round bright objects, have such wide tails, so the Moffat halo looks natural where a Gaussian looks too sharp. The cosine factor takes it to zero at $r=8a$, so the kernel has a finite size. $g_c=0.3$ and $g_h=1.6$ are the strengths. The widths $s_c=1.5\,f_c\,b^{0.125}$ and $a_h=7\,f_h\,b^{0.175}$ (base pixels) grow with the brightness ratio $b=\lambda/\operatorname{median}\lambda$ and with the page's size factors $f_c,f_h$. $S(A)=(1-s)\,Y(A)+s\,A$ with $s=1.4$ raises the colour saturation of the added light about its own grey ($Y$ is the luminance).

**Why three parts.** $S$ is linear, so the approved glow is $T+C+H$ (exactly, except where a floor of 0.05 times the grey acts). Each part is warped on its own (section 8) and stored on its own. The page can then change the weight of each part without a new build. Only a new glow size needs the glow made again. On a test layer the light was 44 % trail, 9 % core glow, 47 % halo glow (`docs/steps_2_6.md`).

### 9.3 From light to a picture on the screen

Light is linear, a screen is not. So the app maps the summed layer to a display value:

$$\text{out}=\min\Bigl[1,\ \text{gain}\cdot\tfrac12\Bigl(\frac{\text{layer}}{p_{\rm ref}}\Bigr)^{\gamma}\Bigr],\qquad p_{\rm ref}=0.5\ \operatorname*{median}_{m}\ \hat T_m$$

"layer" is the sum over the chosen meteors of $w_TT_m+w_CC_m+w_HH_m$. The sliders are the brightness (gain), the stretch exponent $\gamma$ and the weights $w$. $\hat T_m$ is the 99th percentile of the luminance of meteor $m$'s trail, so $p_{\rm ref}$ (light per base pixel) sets the scale of the display. With gain 1 and $\gamma=1$ a trail at the median peak gives out = 1, which is white (arithmetic: the peak is $p_{\rm ref}/0.5=2\,p_{\rm ref}$, so out $=\tfrac12\times2=1$). The comment in `render_out` still says mid-grey. It is older than the factor 0.5. A stretch exponent $\gamma<1$ lifts faint light.

The page shows the base with the layer in Screen blend:

$$\text{result}=1-(1-b)(1-m)$$

$b$ is the base and $m$ the layer, both in $[0,1]$. **Why this formula.** Invert both pictures, multiply, invert the product. A black layer ($m=0$) leaves the base unchanged. A white layer gives white. The result never exceeds 1. The result is exactly $b+m(1-b)$: the layer adds light, but less where the base is already bright. For $b=m=0.5$ the result is 0.75 (arithmetic). It is the formula of Photoshop's Screen mode.

Since version 1.3 each meteor is first multiplied by a colour matrix (white balance) and by one factor (uniform brightness): [version_1_3.md](version_1_3.md). At their zero settings both do nothing.

### 9.4 Fast preview, and the export

Each meteor is stored at full size and at reduced sizes ($L=1,2,4,\dots$: one stored pixel is the mean of $L\times L$ base pixels, so the light per pixel is kept). A change of filter, weight, brightness or stretch sums the stored parts again, in 0.1–0.8 s (docs). Below 100 % the picture is approximate, because the display mapping acts on the mean of the pixels, and the mapping is not linear.

The export uses level 1 only and writes a 16-bit TIFF (zlib) of the size of the base. On a black background it holds the three colours $m=\text{out}$. On a transparent background it also holds an opacity $\alpha=\max(m_R,m_G,m_B)$, with the colours stored premultiplied (associated alpha). A layer in Normal mode gives $m+(1-\alpha)\,b$. For the strongest channel this equals the Screen result $b+m-bm$. For the weaker channels $\alpha b>mb$, so Normal mode is a little darker for a coloured meteor over a bright part. In Screen mode both files give the same picture. A `.json` list of the meteors, the filter and the settings is written beside the TIFF. The export never contains the base.

**In the app.** `compose_job.py` (`photometric_factor`, `light_per_deg`, `P_REF_KAPPA`, `render_out`, `export`, `quick`, `glowserver`), `meteorstate.py` (`denoise`, `glows`, `glow_block`, `GLOW`, `trail_peak`), `meteor_search_card/overlay_soft.py` (`soften_arrays`, `moffat_kernel`, `saturate`), `layerview.py` (`LayerView.image`, `region`, `export`), `app.py` (`/api/compose/view`).

**Where it can fail.** The brightness is relative. It is not matched to the base's stars, and $E=M/k$ neglects the differences of extinction across the field (docs). The glow is a look, not measured light. Not tested (`docs/steps_2_6.md`): the solve on a 16-bit base (only reading), a full-size transparent TIFF in Photoshop (a 700 × 700 crop was), a screen with a display scale other than 100 %.

**Check yourself.** (1) Why does the glow not change the brightness of the trails? Answer: the display scale $p_{\rm ref}$ is set from the trail peaks alone. (2) Two layers of 0.3 each are screened one after the other onto a black base. What is the result? Answer: $1-0.7\times0.7=0.51$, less than the plain sum 0.6.

## 10. What is exact, what is a fit, and what rests on your judgement

"Exact" means exact geometry or arithmetic, up to numerical precision. "Fit or approximation" means a model fitted to data, a rule with tuned tolerances, or a numerical shortcut. "By eye" means that a person decides. The last column says where a language model (Claude) had a hand.

| Step | Kind | Language model involved? |
|---|---|---|
| Streak search, rejection tests (3) | Fit or approximation: rules with tolerances set by hand | no |
| Verdicts M, N, U (3.5) | By eye | **yes, in the test run.** The app itself has no language model. In the run `Geminid` a language model (Claude) gave the first verdict on nearly every candidate; the user then checked the unsure ones and can overrule any of them. |
| Lens formula, great circle, radiant test, warp (2, 5, 6, 8) | Exact geometry | no |
| Lens parameters, frame rotations, dense star list (4) | Fit | **yes.** The 173 named stars were typed from memory by Claude, not taken from a catalogue (headers of `bright_stars.csv` and `bright_stars_winter.csv`). They start the blind solves and fix the sky coordinates of `refstars.npz`. Checked on 22 Dec against HYG 4.0: all 173 lie on a catalogue star, median distance 1.9 arcsec, largest 57 arcsec (Arcturus, from its own motion over 25 years). |
| Test against chance (4.2) | Fit or approximation: thresholds from 813 frames (docs) | no |
| Track refinement, cut-out, light, clock offsets (5, 6) | Fit and statistical rules | no |
| Base solve, local star fit (7, 8) | Fit (polynomials, affine) with tests against the picture | no (the list HYG 4.0 is a published catalogue) |
| Two clicked stars and their names (7.3) | By eye | no |
| Brightness factor and light (9.1) | Physical model; extinction differences across the field are neglected (docs) | no |
| Denoise and glow (9.2) | Display processing, not measured light. Sizes and constants chosen by eye | no |
| Brightness scale, sliders, stretch (9.3) | By eye (the factor 0.5 too) | no |
| Export (9.4) | Exact up to 16-bit rounding | no |

In short, the pixel processing and the geometry are ordinary numerical code. I searched the app, the finder, `meteor_registration` and the glow code for neural-network, generative-model and language-model calls and found none. A language model was involved before the run in two ways that enter the results: it typed the table of named stars, and it gave the first verdict on nearly every candidate. A wrong entry in the typed table would show up as an outlier in the fit. The separate solver `sky_solve` agrees with the app's frame solutions within 0.004–0.09° over 95 % of the picture on 18 frames (docs). The typed coordinates were also compared directly with the HYG 4.0 catalogue, and all 173 agree within 57 arcsec (0.016°) (same source as above).

## 11. Known limits

Each limit has its evidence and the file it comes from. Most were explained in the part where the step is described. This is the full list.

1. **The search reads the camera's preview, not the RAW data.** On one card the preview search found 174 of 183 checked meteors, the RAW data 107. A preview under 1500 px is refused (`mf/exif.py`).
2. **Faint satellite flashes cannot be told from faint meteors.** See section 3.5.
3. **Cameras are told apart by model in the search and by top folder in the sorting.** See section 6.2.
4. **The Geminid test is geometric only.** The direction of motion is unknown and the distance to the radiant is not limited. About 5 % of random meteors would pass (section 6.1, my estimate).
5. **The Earth's rotation during the exposure is not modelled.** See section 5.2. My estimate is 0.010° for 5 s, about 0.6 px at 57 px/deg. I found no test of it in the docs.
6. **A lens that is wrong only near the picture edge can pass the test.** See section 4.2.
7. **The star list of the lenses is the app's own.** See section 4.2.
8. **Where the base has no usable stars, no meteor is placed.** See section 7.3 and 8.3.
9. **Brightness is relative, and the glow is not measured light.** See section 9.4.
10. **Not tested** (`docs/steps_2_6.md`): the solve on a 16-bit base (only reading), a full-size transparent TIFF in Photoshop (a 700 × 700 crop was), a screen with a display scale other than 100 %.

## 12. What I could not confirm

- That the Earth's rotation is not modelled rests on a search of the project for `OMEGA` (the app's only hit is the definition) and for `sidereal` and `rotation` in the app code. An effect hidden in the star fits is possible. Other scripts in `meteor_search_card` use `OMEGA` to predict the frame direction from the clock. The app takes only two helper functions from that folder (`same_line` and `along_inside` from `overlay_meteors.py`) and does not use that prediction.
- The three explanations in this article that go beyond the code (the $\sqrt{12}$ in section 3.3, the area ratio in section 8.2 and the reason for the Moffat tail in section 9.2) are my own derivations of why the formulas have the form they have. The code and the docs state the formulas, not the reasons.

## Glossary

- **Great circle.** The intersection of a sphere with a plane through its centre. The shortest path between two points of a sphere lies on one.
- **Direction (unit vector).** A vector of length 1. It stands for a point on the sky, without a distance.
- **Rotation matrix.** A $3\times3$ matrix $K$ with $K^{\mathsf T}K=I$. It turns vectors without stretching them. Its inverse is its transpose.
- **Right ascension, declination.** The longitude and latitude of the sky, in the frame of the Earth's axis and the equinox.
- **J2000.** The fixed sky frame used by the star list, defined by the equator and equinox of the year 2000.
- **Equisolid, rectilinear, equidistant, stereographic.** Four rules for how a lens turns the angle from the axis into a radius on the sensor (section 2.3).
- **Focal length in pixels.** The focal length divided by the pixel size. It is the number of pixels per radian near the centre.
- **Radial and decentring terms.** Small corrections to the ideal lens: the first bend the radius, the second shift the image sideways.
- **Linear light.** Pixel values that are proportional to the number of photons. A JPEG stores a nonlinear (sRGB) version.
- **RAW file.** The sensor data before the camera has processed it. It is linear. A RAW file usually holds a small JPEG preview.
- **Phase correlation.** A method that finds the shift between two pictures from the phase of their Fourier transforms.
- **Eigenvalue of the covariance.** The variance of a group of points along one of its principal axes.
- **Soft-L1 loss.** A fitting loss that acts like a square for small residuals and like an absolute value for large ones.
- **Residual, hold-out.** The residual is the gap between a fit and the data. Hold-out means data left out of the fit and used only for testing.
- **Radiant.** The point of the sky from which the meteors of a shower seem to come. It is the vanishing point of their parallel paths.
- **Stereographic projection.** A map of the sphere onto a plane, from the opposite pole. It keeps small shapes.
- **Four-star code.** Four numbers computed from four star positions. They do not change when the picture is moved, turned or scaled.
- **Tile.** A square part of the base picture, about 16° wide, with its own pixel-to-sky polynomial.
- **Jacobian determinant.** The factor by which a change of coordinates changes areas.
- **Moffat kernel.** A smoothing shape with a power-law tail. It looks like the wide halo of a real star image.
- **Screen blend.** A way to add light to a picture without exceeding white: $1-(1-b)(1-m)$.
- **Associated alpha.** A transparency channel stored together with colours that are already multiplied by it.
