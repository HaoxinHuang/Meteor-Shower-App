# Version 1.3: uniform brightness and white balance

Two additions to steps 6b and 6c (25 Dec 2026). Both act at once on the stored layer, so no new build is needed. With all new settings at zero the picture is the same to the last bit as in version 1.2.4 (*measured*).

```text
Stored meteor m: trail T, core glow C, halo glow H (linear light)
        ▼
White balance: multiply the colour by the matrix A_m                       [NEW]
        ├─ "same white balance for all cameras" → take the camera's setting out
        └─ temperature and tint, for all cameras and for one camera
        ▼
Strengths of the three parts, saturation of the glows
        ▼
Uniform brightness: multiply the whole meteor by one factor g_m            [NEW]
        ▼
Sum over the meteors → brightness, stretch → Screen on the base picture
```

Part of a Geminid panorama before and after: [picture](../../pictures/even_en.jpg).

## 1. Uniform brightness (`even`)

**Idea.** Bright and faint meteors differ much more than a picture can show. One factor per meteor makes them alike and keeps the form of each: trail and glow change together. The stretch slider is different. It works on every pixel, so it also makes the glow of each meteor wider and flatter.

Let $p_m$ be the peak of the trail of meteor $m$ (99th percentile of its luminance, light per base pixel) and $p_0$ the median of $p_m$ over the placed meteors. With the slider $u\in[0,1]$:

$$g_m=\left(\frac{p_0}{p_m}\right)^{u},\qquad \text{shown peak}=g_m\,p_m=p_0^{\,u}\,p_m^{\,1-u}$$

$u=0$ is the natural brightness. $u=1$ gives every trail the same peak $p_0$. A bright meteor gets darker, a faint one brighter. The shown peak follows the measured peak to the power $\gamma=1-u$.

**Limit for faint meteors.** A trail weaker than the noise of its photo is stored as a row of spots (section 9.2 of [mechanism.md](mechanism.md): the noise gate). Raising it shows only the spots. The mean signal to noise of the raw trail, $S_m$ (light within 2 px of the path, divided by the noise of one pixel), tells which ones these are. So for $g_m>1$:

$$g_m\to 1+a\,(g_m-1),\qquad a=\min\Bigl[1,\max\Bigl(0,\frac{S_m-0.7}{0.6}\Bigr)\Bigr],\qquad g_m\le 10$$

*Measured* on 435 placed meteors (share of the trail, without its first and last tenth, above 15 % of its own peak):

| $S_m$ | meteors | share, median | share, lowest |
| --- | --- | --- | --- |
| below 1 | 25 | 0.55 | 0.22 |
| 1 to 1.5 | 17 | 1.00 | 0.63 |
| 1.5 to 3 | 165 | 1.00 | 0.40 |

*Measured* effect, ratio of the peaks at the 95th and the 5th percentile:

| slider | 262 Geminids | all 435 |
| --- | --- | --- |
| 0 | 24.7 | 38.5 |
| 0.5 | 5.4 | 7.5 |
| 1 | 1.0 | 1.8 |

Kind of choice: a look, not a measurement. After it, brightness in the picture no longer tells which meteor was brighter.

## 2. White balance (`colour`)

**Why the colours differ.** A RAW photo is developed with the white balance that the camera was set to, $\mathbf c=M\,\mathrm{diag}(\mathbf w)\,\mathbf r$. $\mathbf r$ is the RAW light, $\mathbf w$ the three factors in the file, $M$ the camera's colour matrix (camera to linear sRGB, white stays white). Different settings, or an automatic one, give different colours for the same light.

**Same white balance for all cameras (`match`).** With the factors $\mathbf w_0$ of daylight (D65) instead of $\mathbf w$:

$$\mathbf c'=M\,\mathrm{diag}(\mathbf w_0)\,\mathbf r=D\,\mathbf c,\qquad D=M\,\mathrm{diag}(\mathbf w_0/\mathbf w)\,M^{-1}$$

This is an exact rearrangement: the photo need not be developed again. $\mathbf w$ and $M$ are in the head of the RAW file. The app reads them once per photo (416 photos: 23 s) and keeps $D$ in `compose\photo_colour.json`. *Measured* against a new development at daylight, 8 cameras (Olympus, Nikon, Canon, Sony): difference 0.1 % of the brightness or less in the median, 0.4 % or less for 99 % of the pixels.

**Temperature $t$ and tint $m$** ($-100$ to $100$). The value for all cameras and the value for the meteor's own camera are added:

$$A=\mathrm{diag}\bigl(2^{t/100},\,2^{-m/100},\,2^{-t/100}\bigr)\,D$$

$t>0$ is warmer, $m>0$ goes towards magenta. $A$ is divided by the brightness it gives to grey light, so the slider does not change the brightness of grey. The glows are stored with the saturation 1.4; it is taken out before $A$ acts and put on again afterwards. This is exact except where a colour stopped at the floor of 0.05 times the grey.

*Measured* on 34 meteors that two different cameras saw (signal to noise above 2). For the same meteor the ratio red / blue should be the same:

| | median factor between the two cameras | 90 % |
| --- | --- | --- |
| as the cameras were set | 1.74 | 2.34 |
| same white balance | 1.25 | 1.89 |

The rest is noise of faint trails and the different colour filters of the cameras.

**Limits.** JPEG and TIFF photos without a RAW file carry no such numbers: they keep their colour, and the page says how many they are. Use the sliders for their camera. DNG files were not tested. The switch needs the photo folder once. Daylight makes most meteors a little yellow (their true colour under that setting); move the temperature to the left if you like them whiter.

## 3. Where it is in the code

| What | Where |
| --- | --- |
| $g_m$ and its limit | `layerview.py`: `even_gain`, `LayerView.gains` |
| $A$, $D$, reading the RAW files | `colour.py`: `matrix`, `glow_matrix`, `daylight`, `read` |
| both applied to a meteor | `layerview.py`: `LayerView.region` |
| command line | `compose_job.py`: `--even`, `--colour`, step `colours` |
| requests | `even=`, `colour=` in `/api/compose/view`, `layer` and `export`; step `colours` in `/api/compose/run` |
| page | `web/index.html` sections White balance and Display, `web/main.js` (`WB`, `readBalance`) |

The list next to the exported TIFF (`.json`) holds the settings (`uniform`, `white_balance`) and the factor of each meteor (`factor`).
