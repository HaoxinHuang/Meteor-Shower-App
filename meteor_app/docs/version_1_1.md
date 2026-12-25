# Version 1.1 (2026-12-23): what is new, how it works, how it was tested

Numbers marked *measured* come from tests on this PC. What is not tested is in the last section.

```text
Scan the photo folder
        │
        ├─ RAW file with a large preview → the preview is searched, as before
        └─ no preview, or under 1500 px → picture developed from the RAW data                [NEW]
        ▼
Star motion of each session, from up to 15 pairs of frames                                   [CHANGED, finder 1.2]
        ▼
Search, then marks by eye, or many marks in one request (an AI assistant)                    [NEW]
        ▼
Lens of each camera: sensor width from the camera data, other sizes when it fails            [CHANGED]
        ▼
Measure the meteors: RAW, or the JPEG / TIFF frame itself when there is no RAW               [CHANGED]
        ▼
Sort: every shower of the IMO list, not only the Geminids                                    [CHANGED]
        ▼
Look: colour of the glow (`sat`); a small picture and a help text at every slider            [NEW]
```

## 1. Star motion (finder 1.2)

A meteor is a streak that is not there in the frame before and after. A star moves between frames, so each frame is compared with the brightest value of its neighbours within $d$ pixels:

$$d=\lceil v\,(\Delta t+t_{\rm exp})\rceil+1$$

$v$ is the motion of the stars on the picture (px/s, `star_rate_px_s`), $\Delta t$ the pause between two exposures and $t_{\rm exp}$ the exposure time (s). When $v$ is too large, $d$ is too large, and faint meteors near stars are lost. Before, $v$ came from three pairs of frames per session. On the night of 15 December (3005 frames) clouds near the end spoiled it. Now up to 15 pairs, spread over the session, are used, and their median is taken. In one pair, picture tiles that move more than 4 × the median + 2 px are left out: the sky moves as one piece, and a black foreground gives chance matches.

Results: `..\meteor_finder\VALIDATION.md`, section 9. In the dark hours of 15 December 136 of 137 confirmed meteors stay and 38 new candidates appear (*measured*; all looked at by eye: 34 show a trail in one frame only, 2 are satellites, 2 show nothing).

## 2. Cameras (`cameras.py`)

**Camera data.** Model, time, exposure, focal length and lens are read from the RAW file when the preview does not carry them.

**Sensor width** $w_s$ (mm), which the lens search needs: from the focal length for full frame, $w_s = 36\,f/f_{35}$, or from the stated pixel pitch. Before, every model but seven was taken as full frame. That is wrong by a factor 1.5 for APS-C and 2 for Micro Four Thirds.

**Lens search.** The attempts follow each other until the stars prove one (`lens_attempts`):

```text
sensor width from the camera data, focal length from the file
        ├─ under 20 mm → also stereographic and equidistant fisheye
        ▼
three other common sensor widths (35.9, 23.5, 17.3, 13.2, 43.8 mm)
        ▼
focal length ignored: 8-135 mm on full frame
```

Test with artificial star fields of 11 cameras, two fields each (APS-C, Micro Four Thirds, medium format, phone, wrong sensor width in the file, manual lenses without data, three fisheye types): all found, median position error ≤ 0.1 px, largest ≤ 1.1 px, 7-105 s (*measured*).

**RAW file without a large preview.** The picture is developed from the RAW data (2600 px on the long side) in two steps. Both imitate a camera JPEG and are approximations made for the search only. The meteor's light is always measured on the RAW data.

1. Noise reduction: each detail $d$ of 1, 2 and 4 px size becomes $d\cdot\max(0.35,\ 1-(k\sigma/d)^2)$, with $\sigma$ the measured noise of that size.
2. Tone curve: linear light $L$ above the level of the sky $L_0$ becomes $L_0\,(L/L_0)^3$. Below $L_0$ it stays. Then the mean of the sky is set back to its old value, because the finder calls a bright sky "twilight".

The noise that stays makes chance rows of 13-15 px, about one in four frames. So trails under 16 px are left out in developed pictures (previews: 12.5 px).

Test with files whose camera preview was ignored. "Known" are the confirmed meteors of the search in the previews (*measured*):

| Photos | known meteors found | other candidates |
| --- | --- | --- |
| Nikon Z 8, 60 frames, 8 s | 9 of 16 | 17 (previews: 23) |
| Olympus E-M1 III, 149 frames, 5 s | 14 of 16 | 3 (previews: 1) |

The counts are from the full searches with the 16 px rule applied to their tables; the rule itself was run on 30 of the Olympus frames (4 candidates, all real, before 12). The missed ones are the faintest. Two faults were found and corrected on the way: a black foreground gave a false star motion of 100 px, and a sky that the tone curve made brighter was called twilight. Each of them alone gave 0 of 16.

**Frames that are only JPEG or TIFF.** Stage 5 uses the RAW file of the same name when it is there. When not, it takes the picture itself, brought back to linear light by the sRGB curve. Test with 50 camera JPEGs of a Canon R6 against the RAW files: 13 of 13 meteors measured, distance of the track from the RAW track 0.88 arcmin (median) and 1.89 (worst). Their light is 0.81 of the RAW light (median, 0.52-1.14), because the camera's tone curve stays in it (*measured*).

## 3. Showers (`showers.py`)

35 showers from the 2026 Meteor Shower Calendar of the International Meteor Organization (Tables 5 and 6). A meteor with the ends $\mathbf a,\mathbf b$ (unit vectors on the sky) can belong to a shower with the radiant $\mathbf r(t)$ when

$$\arcsin\left|\frac{\mathbf a\times\mathbf b}{|\mathbf a\times\mathbf b|}\cdot\mathbf r(t)\right|\le\tau,$$

the radiant is not between $\mathbf a$ and $\mathbf b$, and the date is in the shower's activity. The tolerance is $\tau=3°$ for the Geminids, as before. For slow showers it is wider, because the Earth's gravity bends their paths: $\tau=\max(3°,\ 1.2°+\Delta z)$ with $\Delta z$ the shift of the radiant at 60° from the zenith.

About $\sin\tau$ of all meteors fit by chance (5 % for 3°). The page shows this number (`chance`) next to the count. A count close to `chance` is no proof of the shower.

The Geminid radiant is the same formula as before, so an old selection stays the same. Results made with version 1.0 need "Sort the meteors" once to show the other showers.

## 4. Colour of the glow (`sat`)

For the added light $\mathbf A$ (three colours) with the brightness $Y=\mathbf A\cdot(0.30,0.50,0.20)$ and the colour $\mathbf c=\mathbf A/Y$:

$$\mathbf A' = Y\,\max\big(1+s\,(\mathbf c-1),\ 0.05\big)$$

$s=0$ gives grey, $s=1$ the picture of version 1.0 exactly, up to $s=3$. It works on the two glows. The trail itself keeps its colour.

## 5. An AI assistant drives the app

`AI_GUIDE.md` in the packed app (source: `package\guides\AI_GUIDE.md`) holds the requests in order. New for this: `POST /api/verdicts` (many marks at once), `GET /api/job?wait=60` (answers when the job ends), and a clear sentence when a step is asked too early (`verdicts.missing`).

The window follows the assistant: `POST /api/window/open` shows any page, and `?look=...&f=...` in the page address sets the sliders and the filter once.

Test on 2026-12-23: a separate AI assistant (Claude) got only `AI_GUIDE.md`, the packed app, 556 RAW photos (Canon R6, Olympus E-M1 III) and a panorama of 445 megapixels. It worked through all stages by itself, with one stop for the check of the marks (*measured*):

| Step | Result |
| --- | --- |
| Requests | all 143 recorded requests accepted (status 200) |
| Marks | 94 candidates: 88 as in the earlier check by eye; 4 real meteors only "unsure"; 2 marked M where the earlier check says N |
| Layer | 67 meteors measured, 46 placed, 35 of them Geminids |
| Time | search 4.3 min, base picture 3.6 min, new glow size 4 s |

The assistant named 22 places in the guide that were unclear, wrong or missing. They are corrected, except these limits of the app: a meteor that the search missed cannot be added, and the TIFF carries no colour profile. The corrected guide was not tested again from the start.

One fault appeared while filming: a page stayed empty, because one of its scripts had not arrived. The cause was not found: 237 further page loads, 162 of them while a job started, showed no fault. The page now loads itself again when a script is missing (tested by cutting the connection on purpose), and the server lets more connections wait.

The list of the exported meteors (`geminids.json`) now also holds the glow sizes (`glow_sizes`).

## 6. Test of the packed app

`package\test_package.py` ran every function of the unpacked ZIP `Meteor-App-1.1-windows.zip` (built 2026-12-23 11:56) in 503 s without a fault. Photos of three cameras, folder names with Chinese and Japanese letters. All 18 error messages are plain sentences. Compared with the source version: 68 files, the pixels of both TIFF layers are identical, one difference in the lists (the new entry `glow_sizes`; the source test ran before it was added). The app also starts with its window when Windows has marked all 1197 files as downloaded (*measured*, all on this PC).

## 7. Not tested

- Real photos of other brands than Canon, Nikon, Olympus and Sony (Adobe DNG files made from them were read). The camera data of the others come from artificial tests.
- HEIF pictures cannot be read. The scan says so.
- Showers other than those of December have not been tried with real photos.
- The translations were not checked by a native speaker.
- The app was not tried on another PC.
