**English** · [中文](README.zh-CN.md) · [日本語](README.ja.md)

# Meteor App

**Finds the meteors in a night of photos and places them on your finished sky picture, at the right position among the stars.**

[![Trailer of Meteor App, 35 seconds](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/trailer_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/trailer/)

*The trailer: 35 seconds, with sound. A click opens the player.* **[Download the app, free](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/latest)**

![262 Geminids on one sky picture](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/result.jpg)

*262 Geminids of several cameras and nights on one panorama. Every meteor was placed by the stars around it in its own photo.*

No generative AI: every meteor comes from the RAW data of its own photo. Everything runs on your computer. Your photos are only read, never changed, and the app sends nothing to the internet.

## Download

**[Get the newest version](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/latest)**: free, no Python needed. English, 中文, 日本語.

| Computer | File | First start |
|---|---|---|
| Windows 10 or 11 (64 bit) | `Meteor-App-…-windows.zip` | Unpack the whole ZIP, then start `Meteor App.exe`. At the warning of Windows: "More info", "Run anyway". |
| Mac with an Apple chip (M1 or newer), macOS 12.3 or newer | `Meteor-App-…-mac-apple-chip.zip` | Unpack the ZIP, move the app to Applications, open it. At the warning of macOS press "Done", then open System Settings > Privacy & Security and press "Open Anyway". On macOS 12 to 14: click the app with the right mouse button, then "Open". |

The warning comes once, because the app has no paid signature. Each ZIP holds a guide: `START_HERE.txt`, `使用说明.txt`, `はじめにお読みください.txt`.

### No meteor photos at hand?

**[Download the test photos](https://haoxinhuang.github.io/Meteor-Shower-App/test_photos/Meteor-App-test-photos.zip)** (18 MB): 24 small photos, 5 of them with a meteor, and a sky picture to place them on. The guide inside leads through all stages in about 5 minutes and gives the answer at the end.

### New in version 1.3.2

- **Long meteors to their real ends.** The app follows the light of a meteor as far as it goes, and keeps its faint tail.
- **Stitched panoramas.** A meteor beside a stitching seam is now placed too, if the stars around it prove its position.
- **Check by eye:** zoom with the mouse wheel, up to the whole photo, and drag the picture.
- **Two cameras, one meteor.** It is shown only once.

Results from an earlier version still work. To get the full lengths, measure and sort the meteors again in stage 5 and build the layer again; the app reminds you.

## Videos

[![Demo video, 30 seconds](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/demo.jpg)](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/meteor_app_demo_30s.mp4)

*Demo video, 30 seconds, without sound. A click downloads it (9 MB).*

| Guide, without sound | English | 中文 | 日本語 |
|---|---|---|---|
| **Use the app by hand**, 4 minutes | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-en.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-zh.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-guide-ja.mp4) |
| **Let an AI assistant use it**, 3 minutes | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-en.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-zh.mp4) | [MP4](https://github.com/HaoxinHuang/Meteor-Shower-App/releases/download/v1.2.4/Meteor-App-AI-guide-ja.mp4) |

The files have 40 to 69 MB. The window in the first guide is from version 1.0 and looks slightly different now. What is new since version 1.3 is not in the videos. The Sky Solver, shown for a moment at the end of the second guide, is a separate program that is not on this page.

## What it does

```text
Choose a folder of night photos (RAW or JPEG, several cameras are fine)
        ▼
Search: streaks that appear in one photo only
        ▼
You check the candidates by eye: meteor, no meteor, unsure
        ▼
Find the lens of each camera from the stars in its photos
        ▼
Cut each meteor out of the RAW data and sort it by meteor shower (35 showers)
        ▼
Find the stars in your finished picture (one photo, a stack or a stitched panorama)
        ▼
Place every meteor by the stars near it; set brightness, colour and glow while you watch
        ▼
Write one 16-bit TIFF layer, black or transparent, for Photoshop or another editor
```

A meteor whose surroundings do not show enough stars in your picture is left out. It is never forced in.

### The steps in pictures (click to enlarge)

| | |
|---|---|
| [![Find the meteors](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_1_find_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_1_find_en.jpg) | [![Identify the stars](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_2_sky_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_2_sky_en.jpg) |
| [![Sort by meteor shower](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_3_sort_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_3_sort_en.jpg) | [![Place by the stars](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_4_place_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_4_place_en.jpg) |
| [![Enhance the meteor](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_5_enhance_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_5_enhance_en.jpg) | [![Merge with your picture](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_6_merge_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/step_6_merge_en.jpg) |

[![Make the meteors match: brightness and colours as photographed, and evened out](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/even_en.jpg)](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/even_en.jpg)

*Since version 1.3: one white balance for all cameras, temperature and tint for all cameras or for one, and a slider that makes faint and bright meteors alike.*

![Check by eye: a satellite in all three photos, a meteor in only one](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/app_review.jpg)

*Check by eye. The upper line is in all three photos: a satellite. The lower one is in one photo only: a meteor.*

![The page with the meteors on the picture](https://haoxinhuang.github.io/Meteor-Shower-App/pictures/app_meteors.jpg)

*The last stage. The picture follows the sliders.*

## Which photos work

- Many photos of the same night from a tripod, one after the other. The app compares each photo with those before and after it.
- RAW files of all usual brands and JPEG. Tested with real photos of Canon, Nikon, Olympus and Sony; other brands are read with the same library (LibRaw) but were not tried with real meteor photos.
- Speed (measured on one PC, Intel i7-14700F): 11,035 RAW photos were searched in 9 minutes.

## Known limits

- The search reads the preview inside each RAW file. Cameras without a large preview find fewer faint meteors.
- A faint flash of a satellite cannot always be told from a faint meteor. That is why you check by eye.
- A stitched panorama jumps by some pixels at its seams. A meteor that crosses a seam cannot fit on both sides (in tests up to 6.5 px off).
- A faint tail is found by statistics; a few added tails may be stars or noise on the same line.
- The common white balance needs RAW files. JPEG photos keep their colour; temperature and tint work for them too. DNG files were not tested.
- Not tested: star trackers, telephoto lenses, moonlit skies, and thousands of photos on a Mac. The Mac version was tested on one MacBook Air (M1, 8 GB), last with version 1.2.3. The Mac file of version 1.3.2 has been checked on Windows only.
- The Chinese and Japanese texts were not checked by a native speaker. Corrections are welcome.

## Problems and ideas

Please open an [issue](https://github.com/HaoxinHuang/Meteor-Shower-App/issues). Write which computer you have and what you did. If the app stopped with a message, add its file `error.txt`; `START_HERE.txt` says where it is. Photos are usually not needed.

An AI assistant that can run commands on your computer can use the app for you: `AI_GUIDE.md` in the ZIP holds the steps.

## For programmers

Start from the source on Windows:

```text
python -m pip install -r requirements.txt
python meteor_app/app.py                      the page opens in the browser
python meteor_app/start_window.py             the same app in a window of its own
python meteor_app/selftest.py --no-window     test of the whole app on small artificial photos, about 2 minutes
```

Tested with Python 3.13 on Windows 11. `meteor_app/package/build.py` makes the Windows ZIP, `build_mac.py` the Mac ZIP; the top of each script lists the parts it needs.

| Folder | Content |
|---|---|
| `meteor_app` | the app; its [README](meteor_app/README.md) explains every stage and file |
| `meteor_app/docs` | the method: [a guided tour with the mathematics](meteor_app/docs/mechanism.md), [equations and tests](meteor_app/docs/steps_2_6.md), changes of [1.1](meteor_app/docs/version_1_1.md), [1.2](meteor_app/docs/version_1_2.md), [1.3](meteor_app/docs/version_1_3.md), [1.3.1](meteor_app/docs/version_1_3_1.md) and [1.3.2](meteor_app/docs/version_1_3_2.md) |
| `meteor_finder` | the meteor search, also usable alone from the command line |
| `meteor_registration`, `meteor_search_card` | shared modules: star detection, camera model, glow |

The folders must stay next to each other. The code was written with the help of an AI assistant (Claude).

## Licence

[MIT](LICENSE): use it, change it, share it; keep the name of the author. The star list has a licence of its own (CC BY-SA 4.0), see [CREDITS.md](CREDITS.md). The pictures in `pictures`, the test photos, the trailer and the demo video show real night photos and are not under the MIT licence; please ask before you use them elsewhere.
