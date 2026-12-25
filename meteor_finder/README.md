# Meteor finder

Finds meteors (shooting stars) in a night of photos and copies the meteor frames to a new folder.

## What you need

- A folder of night-sky photos from **one camera on a tripod**, taken **one after another** (interval or continuous shooting). Exposures of a few seconds to a minute.
- The photos as **JPEG** (or 8-bit TIFF/PNG). RAW+JPEG is ideal: the RAW files are copied along with the JPEGs. RAW-only folders work too, through the preview picture stored in each RAW file (needs the Python package `rawpy`); a few faint meteors are lost that way.
- Python 3.9 or newer with numpy, scipy and Pillow (`python -m pip install -r requirements.txt`).

## The easy way: ask Claude

Open this folder in Claude Code (or give Claude this folder) and say, for example: *"Find the meteors in my photos."* Claude reads `SKILL.md`, asks you for the photo folder and the output folder, runs the search, checks the results by eye and tells you what it found.

## By hand

```
python find_meteors.py selftest
python find_meteors.py run --input "D:\DCIM\100CANON" --output "D:\meteors_2026-12-13"
```

The second command can take 10 to 40 minutes for a few thousand photos. If it stops, run the same command again; it continues where it stopped.

Then open the output folder:

- `summary.md`: what was found.
- `meteor_frames/`: copies of the photos with meteors (and their RAW files).
- `best_dark_frame/`: the darkest, sharpest photo of the night.
- `review/meteors_*.jpg`: one row per meteor: the photo before, the meteor photo, the photo after. A real meteor shows only in the middle picture.
- `meteors.csv`: the list. To drop a false one, write `no` in its `keep` column and run `python find_meteors.py copy --output "D:\meteors_2026-12-13"`.

Your photos are only read. Nothing in the photo folder is changed, and nothing is uploaded anywhere.

## What it does

1. Groups the photos into sessions (same settings, no long break).
2. Measures how far the stars move between photos.
3. Rates each photo's sky: dark, twilight or moonlit, cloudy, or no light.
4. Subtracts the photos before and after from each photo, so that only new light stays. A meteor is a straight streak that is there in one photo only.
5. Rejects:
   - satellites and aircraft, which continue in the next photos;
   - blinking aircraft lights;
   - streaks that sit still from photo to photo (hot pixels, ground lights);
   - streaks on the ground or in cloud.
6. Copies the meteor photos and makes the contact sheets.

## Limits

- Very faint or very short meteors (under about 25 px) are missed.
- Faint satellites, and satellites that flash for under a second, can look like faint meteors, mostly in the evening and before dawn. Check the contact sheets: a satellite usually shows a faint trail further along the same line in the photo before or after.
- The tool does not say which shower a meteor belongs to.
- Tested on one camera (Olympus E-M1 III, 8 mm fisheye, Geminids 2026). See `VALIDATION.md`.
