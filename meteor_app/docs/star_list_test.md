# Test: a complete star list for the base picture (2026-12-22)

Status: the app uses the new list since 2026-12-22, 11:20. A base picture solved before that must be solved again, and its layer built again; page 6a says so.

## Question

A meteor is left out when too few list stars match around it in the base picture. Does the star list of `sky_solve` version 2 (HYG 4.0, 82,790 stars to V 9, whole sky) place more meteors than the app's own list (12,924 stars)?

The app's list was made from the Olympus frames. It holds nearly all stars to V 6.5 in the part of the sky those frames show, and almost none between RA 12 h and 20 h or far south. In all it holds about half of the stars to V 6.5 above Dec −30°.

## The new list alone is not safe

Chance test: the detected stars of the base were moved by 195–230 px, or mirrored about the meteor. No local star fit should pass then.

| List | Placed of 881 (panorama) | Wrong fits accepted |
|---|---|---|
| old | 384 | 0 of 575 |
| new to V 8, no limit | 492 | 16 of 640 |
| new to V 9, no limit | 498 | 350 of 645 |
| new to V 9, at most 400 stars per tile and 200 around a meteor | 493 | 0 of 875 |

The last row is used below. In addition a fit must find at least 40 % of its list stars near the meteor, and at least 3 × chance + 10 %. The true fits find 45 % or more in 99 % of the cases; this limit removed no meteor.

## Results

| | Panorama `hm2_glow_bxt_nxt02.tif`: old → new | Photo `20261215-P1047002.tif`: old → new |
|---|---|---|
| Tiles solved | 43 → 54 of 66 | 5 → 9 of 12 |
| Trusted cells | 1518 → 2476 | 111 → 293 |
| Fit rms / hold-out rms (px) | 0.82 / 1.01 → 0.31 / 0.34 | 0.95 / 1.20 → 0.49 / 0.46 |
| Placed (every view) | 384 → 493 | 9 → 13 |
| Different meteors | 341 → 445 | 9 → 13 |
| of these Geminids | 229 → 281 | 8 → 11 |
| Left out: not on the solved part | 384 → 321 | 860 → 856 |
| Left out: local star fit | 109 → 62 | 12 → 10 |
| Left out: not fully inside | 4 → 5 | 0 → 2 |
| Lost against the old list | 0 | 0 |
| Path difference, placed with both: median / 90 % / largest (px) | 0.56 / 1.37 / 10.3 | 0.79 / 1.07 / 1.45 |
| Base solve, time (s) / memory (GB) | 57 / 4.6 → 93 / 1.6 | 33 / 1.4 → 46 / 1.5 |
| Layer build (s), 5 workers | 306 → 337 | 17 → 17 |

The times were taken with other test runs going on. The old panorama solve also detected the stars; the new one used them again, so its memory is lower.

12 meteors on the panorama differ by more than 3 px. There the list stars left out of the fit are found in 17–50 % of the cases with the old list, and in 50–100 % with the new one.

Picture: star_list_test.jpg. Of the 44 meteors still left out by the star fit inside the panorama, most lie on the ground or in the cloud.

## Are the added meteors in the right place?

- Own stars (no star list needed): the stars around each added meteor in its own RAW frame were carried to the base. Of the 109 added views on the panorama, 79 % (median) of these stars land within 2.5 px of a star of the base; moved stars 4 %. Offset at the meteor: median 0.8 px, 90 % below 1.7 px. The four lowest cases (13–38 %) have offsets of about 1–4 px, mostly near the edge of their frame. No meteor lies in a wrong part of the sky. On the photo one of the 4 added meteors is about 4.5 px off.
- Two cameras, one meteor: 47 pairs placed with both lists lie 0.87 px (old) and 0.88 px (new) apart, median. 5 more pairs with the new list: 0.45 px, largest 0.90 px.
- Scrambled base stars: no solution, on both bases.

## The measurement step does not need the new list

22 frames solved again with the new list to V 8: the meteors move by 0.003–0.038°, at most about 2 px at 57 px per degree.

## The switch in the app (2026-12-22)

Checked with the app's own commands, on copies:

| Base picture | Tiles | Fit / hold-out rms (px) | Meteor views placed | Wrong star fits accepted |
|---|---|---|---|---|
| Panorama | 54 of 66 | 0.31 / 0.34 | 493, the same as in the test (paths equal to 0.03 px) | 0 of 645 |
| Photo | 9 of 12 | 0.49 / 0.46 | 13, the same as in the test | 0 of 50 |
| Photo, base solved with the old list, only the layer new | 5 of 12 | 0.95 / 1.20 | 13 | 0 of 40 |
| `pano_sky_abe_stretched.jpg` | 75 of 75 | 0.31 / 0.34 | 425 | 0 of 70 |
| Panorama reduced 4 times (14 px per degree) | 18 of 24 | 0.34 / 0.45 | 482 | 0 of 170 (old list: 132 of 170) |
| `pano_group02_abe_stretched_small.jpg`, 1318 × 822 px | 2 of 12 (old list: not solved) | 0.67 / 1.30 | not tested | not tested |

Limit: on the reduced panorama 10 of 472 meteors lie more than 5 px (of the reduced picture) from their place in the full picture, at most 13 px; with the old list 16, at most 27 px. The circle of the local fit is 600 px wide on any base, too much sky at that scale.

Start from two picked stars, on the panorama: 12 of 12 random star pairs give a start with both lists (error about 1 px). On the photo only 1 of 8 pairs does, with both lists.

What was changed:

1. Copy the list into `data/` (the credit "HYG 4.0, David Nash, CC BY-SA 4.0" must stay with it, and with any file made from it that is given to others). Keep `refstars.npz` for the light unit.
2. `basemap.py`: 400 brightest list stars per tile, 200 around a meteor, and the share test. `patterns.py`: blind start with the 17,101 brightest stars.
3. Solve the base again and build the layer again. The brightness scale changes a little with the added meteors: the same sliders give an image about 3 % darker on the panorama and about 18 % darker on the photo.


