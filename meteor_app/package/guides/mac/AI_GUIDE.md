# Meteor App: instructions for an AI assistant

For the person: tell your AI assistant "Read AI_GUIDE.md in the Meteor App folder and use the app for me", and give it the folder of your photos and your finished sky picture. The assistant must be able to run commands on this Mac. Everything below is written for the assistant.

You drive the app by requests to a small server that the app runs on this Mac (`http://127.0.0.1:8787`). The person can watch in the app's window and can take over at any time: page and requests show the same data.

## Rules

- The photos are only read. Never change, move or delete them. The results go to the results folder.
- Work with the folder the person named. Ask before a search of more than about 3000 photos (about 0.1 s per photo on a fast computer, 0.5 s or more on a slow one).
- You judge the candidates from small pictures. That is a first pass: tell the person how many you marked, which were doubtful, and ask them to look at the review page. The person decides.
- Meteors are placed by the stars only. A meteor that the app cannot place is left out. Do not try to force it.
- The app sends nothing to the internet. But an AI service on the internet sees the pictures and texts that you open. Say so if the person asks for full privacy, and then leave the marking (step 4) to them.
- Tell the person facts from the answers (numbers, reasons), not guesses.

## Start

```zsh
open -a "Meteor App"                                  # with its window, at port 8787; see below for a start without a window
A=http://127.0.0.1:8787
ask()  { curl -s "$A$1"; }
send() { curl -s "$A$1" -H "Content-Type: application/json" --data-binary "$2"; }
waitjob() { while j=$(ask "/api/job?lines=6&wait=60"); [[ $j == *'"status": "running"'* ]]; do :; done; echo "$j"; }
enc()  { curl -s -G -o /dev/null -w '%{url_effective}' --data-urlencode "=$1" $A/api/window | cut -d'?' -f2-; }      # encodes a text for an address
ask /api/window                                       # {"app": "Meteor App", "version": "1.3", ...}: the app is ready
```

The answer comes some seconds after the start; at the very first start it takes longer. When the app is running already, a second start only shows its window again. If your tool opens a new shell for every command, keep these lines (without `open`) and `run=...` in a small file outside the photo folder and load it each time with `source`.

Without a window, for example over SSH: `"/Applications/Meteor App.app/Contents/MacOS/Meteor App" "/Applications/Meteor App.app/Contents/Resources/app/start_window.py" --port 8787 --no-window &`

macOS asks the person once for each protected place (desktop, documents, downloads, external drives) whether the app may read it. The question waits on the screen: tell the person to press Allow. A folder that seems empty or gives `Operation not permitted` was not allowed yet.

Every tool that can send JSON works. A wrong request gives `{"error": "..."}` with a plain sentence that says what is missing. Paths in an address must be encoded (`enc`). One job runs at a time. A job goes on when your command ends: if your tool allows less time than the job needs, ask `/api/job?lines=6&wait=60` again until `status` is no longer `running`.

## The steps in order

`$run` is the results folder, `$photos` the photo folder, `$picture` the sky picture; the shell puts them into the text because each request below stands in "double" quotes with `\"` inside. When a path holds `"` or `\`, write the JSON to a file and send it with `--data-binary @file`. Start a job, then wait for it: `status` is `finished`, `failed` or `stopped`; the reason is in `log`.

| Step | Request | What it does |
|---|---|---|
| 1 | `send /api/plan "{\"folder\": \"$photos\", \"run\": \"\"}"` | Checks the folder. The answer has `run`: use this results folder from now on. `saved: true` means that an earlier search is there: ask before you search again. |
| 2 | `send /api/scan "{\"folder\": \"$photos\", \"run\": \"$run\"}"` | Job. Cameras, times, sizes. Then `ask "/api/run?dir=$(enc "$run")"` has in `scan`: `cameras`, `unreadable`, `warnings`, `est_minutes`. Tell the person. |
| 3 | `send /api/search "{\"folder\": \"$photos\", \"run\": \"$run\", \"start\": \"\", \"end\": \"\", \"max_sky\": 40, \"min_star_share\": 0.1}"` | Job. `start`, `end`: `2026-12-15 01:00:00`, or empty for all. A stopped search goes on when it is started again. |
| 4 | see "Marking" | M = meteor, N = no meteor, U = unsure |
| 4b | `send /api/copy "{\"dir\": \"$run\", \"dest\": \"\", \"include\": [\"M\", \"U\"]}"` | Job, only if wanted: copies the original photos with meteors. |
| 5a | `send /api/compose/run "{\"dir\": \"$run\", \"step\": \"lenses\"}"` | Job. Finds each camera's lens from the stars. |
| 5b | the same with `\"step\": \"measure\"` | Job. Cuts the meteors out of the RAW files, about 0.3-3 s per photo with a meteor. |
| 5c | the same with `\"step\": \"select\"` | Job. Showers and duplicates. |
| 6a | `send /api/compose/run "{\"dir\": \"$run\", \"step\": \"base\", \"base\": \"$picture\"}"` | Job. Finds the stars of the finished sky picture (TIFF, PNG, JPEG). About 1 minute for a very large one, longer on a slow computer. |
| 6b | `send /api/compose/run "{\"dir\": \"$run\", \"step\": \"quick\", \"n\": 12, \"filters\": $all, \"core_size\": 1, \"halo_size\": 1}"` | Job, if wanted: a fast try with the brightest meteors. |
| 6c | `send /api/compose/run "{\"dir\": \"$run\", \"step\": \"layer\", \"filters\": $all, \"core_size\": 1, \"halo_size\": 1}"` | Job. Builds the layer. Build it with `$all`; choose the meteors afterwards with the filter of `view`, window and `export`. A second build with other glow sizes takes only seconds. |
| look | `curl -s -D head.txt -o look.jpg "$A/api/compose/view?dir=$(enc "$run")&gain=1"` | The picture with the meteors, as JPEG. Open it. The header `X-Count` (in `head.txt`) is the number of meteors shown. |
| 6d | `send /api/compose/run "{\"dir\": \"$run\", \"step\": \"export\", \"filters\": $all, \"background\": \"black\", \"name\": \"geminids\", \"gain\": 1, \"sat\": 1}"` | Job. Writes the 16-bit TIFF layer to `$run/compose/geminids.tif` and the list of its meteors to `geminids.json`. A file of the same name is replaced only with `\"overwrite\": true`. |

Let the person follow in the window. When a step begins, show its page: `send /api/window/open "{\"page\": \"/?dir=$(enc "$run")#s3\"}"`. The pages are `#s1` to `#s5`, `#s6a`, `#s6b`, `#s6c`. Before `$run` is known, use `/#s1`.

`ask "/api/compose/state?dir=$(enc "$run")"` tells what is done in steps 5 and 6: `lenses` (`ok`, `why`), `measure`, `select` (`showers`, `bodies`, `nights`), `base` (`ok`, `why`), `layer` (`summary`: `placed`, `skipped_why`), `quick`.

## Marking (step 4)

1. `ask "/api/candidates?dir=$(enc "$run")"`: each entry of `rows` has `id`, `file`, `time`, `length_px`, `peak_snr`, `verdict`. Print only `rows`: the answer also holds a long list of all photos. One long line can give several candidates.
2. Open the sheets `$run/review/meteors_001.jpg`, `002` ... Each row is one candidate with its number `#id`: the frame before, the frame, the frame after. Yellow marks show about where the line is; the line can be longer. Judge the whole line.
   - **M**: a straight line in the middle picture only. Its light grows and fades towards the ends, or it is cut by the picture edge. A very bright meteor can leave a faint, bent, glowing trail in the next frame: also M.
   - **N**: nothing to see between the marks; a line that goes on in the frame before or after (satellite, aircraft); a row of dots or red and white flashes (aircraft); an even green line across much of the photo, often several with the same direction in the frames around it (laser pointer); the edge of a cloud, a tree or a light on the ground.
   - **U**: a very faint line that you are not sure about. When in doubt use U, not M.
3. For a closer look: `/api/strip?dir=...&key=...` (large, three frames; add `&zoom=1`, `2`, `3` ... for a cut-out 2, 4, 8 times as wide when the streak is longer than the picture, `-1` for a narrower one; add `&x=...&y=...`, both, to look around another place of the photo, in pixels as `x0` and `y0` of the candidate's row) or `/api/overview?dir=...&key=...` (the whole frame with the place marked). Both are JPEG pictures: save them with `curl -s -o strip.jpg ...`. For faint lines the sheets are too small, so do look at these. `key` is in the candidate's row and must be encoded. The sheets `rejected_...jpg` show samples of what the search left out itself; you need not check them. A meteor that the search missed cannot be added.
4. Send many marks at once, by number: `send /api/verdicts "{\"dir\": \"$run\", \"M\": [2, 3, 4], \"N\": [1, 6, 7], \"U\": [5]}"`. The answer has the counts. Sending a number again changes its mark.
5. Show the person the review page: `send /api/window/open "{\"page\": \"/review?dir=$(enc "$run")\"}"`. Wait for their answer before step 5.

Steps 5 and 6 use the meteors marked M and U.

## What can be changed

`all='{"shower": "both", "code": "GEM", "min_deg": 0, "max_deg": 0, "bright_min_pct": 0, "bodies": [], "nights": [], "drop_edge": false, "dedupe": true}'`

- `shower`: `shower` = only the meteors of the shower `code`, `other` = all without it, `both` = all. The codes that fit the photos are in `select.showers` (`GEM` Geminids, `PER` Perseids, `QUA` Quadrantids, `LEO` Leonids ...), with `n` (meteors that fit) and `chance` (how many of them fit by chance). Both count the measured meteors, not the placed ones. A shower with `n` close to `chance` was not really seen: say so. In between (8 with 3 by chance) say that a few may be real. For one shower take a second one, so that `$all` stays: `gem='{"shower": "shower", "code": "GEM", ...}'` with the other entries as above.
- `min_deg`, `max_deg`: length on the sky in degrees, 0 = no limit. `bright_min_pct`: leaves out the faintest share in per cent. `bodies`, `nights`: only these cameras and nights (names as in `select`), empty = all. `drop_edge`: leaves out meteors cut by the frame edge. `dedupe`: one view of a meteor that two cameras saw.
- Look, for `layer`, `export` and `view`, 1 = approved value: `gain` (brightness), `gamma` (below 1 lifts the faint parts), `trail`, `core` (narrow glow), `halo` (wide glow), `sat` (colour of the glow: 0 grey, up to 3). `even` (0-1, 0 = natural) makes all meteors alike in brightness; 0.5-0.8 is a good start when a few bright ones dominate. No new build is needed: ask for `view` again with other values.
- Colour, for `layer`, `export` and `view`: `colour`, for example `"colour": {"match": true, "all": [-20, 0], "cams": {"Camera 2": [10, -5]}}`. `match`: takes each camera's own white balance setting out of its RAW photos and gives all of them daylight. Run the step `colours` once before you use it (job, about 25 s for 400 photos; it needs the photo folder). `all`: temperature and tint for all meteors, -100 to 100; temperature above 0 is warmer, tint above 0 goes to magenta. `cams`: the same for single cameras (names as in `select.bodies`), added to `all`; use it for cameras without RAW files. In the address of `view` the value is encoded JSON.
- `core_size`, `halo_size` (width of the narrow and the wide glow, 0.25-3) need a new `quick` or `layer`. `view` and `export` then use them by themselves. A wider soft light: `halo_size`; a stronger one: `halo`.
- `view` takes `f=` (the filter as encoded JSON) and, for a detail at full size, `level=1&x0=..&y0=..&x1=..&y1=..` in pixels of the picture. The size is in `base.size`. `level=2` (4, 8) is half (a quarter, an eighth) of the size, and the box then counts these smaller pixels: divide the numbers by the level. Judge brightness and glow at full size; the small overview is approximate.
- `background`: `black` (blend mode Screen in Photoshop) or `transparent`. The layer has exactly the size of the sky picture: put it on top of it as a new layer (Photoshop: drag it with the Shift key held). The TIFF carries no colour profile: if Photoshop asks, take the profile of the sky picture. Give the export the same filter and look values as the last `view`.

Show the person your choice before you export. The window then has the same filter and sliders:

```zsh
look='{"gain": 1, "sat": 1.5, "halo": 1.2, "even": 0.6, "colour": {"match": true, "all": [-20, 0]}}'
send /api/window/open "{\"page\": \"/?dir=$(enc "$run")&look=$(enc "$look")&f=$(enc "$all")#s6c\"}"
```

The person can move the sliders afterwards. You do not see these values. Ask for them if they must be in the export, or let the person press Export.

## If something does not work

- `lenses`: a camera is not solved → its frames show few stars, or trails. The reason is in `why`. The other cameras go on.
- `base`: not solved → the picture needs stars that are points. Ask the person for two bright stars in it: `"stars": [{"x": 1234, "y": 567, "name": "Regulus"}, {"x": .., "y": .., "name": "Capella"}]` in the request with `"step": "base"`. `/api/compose/stars` lists the names, `/api/compose/base_thumb?path=...` gives a small copy (the header `X-Scale` is its scale), `/api/compose/snap?path=...&x=...&y=...` moves a point to the nearest star.
- `layer`: `skipped_why` tells why meteors were left out. `not on the solved part of the base`: outside the sky of your picture, or where its stars were not identified. `local star fit`: too few stars around the meteor agree with the map, for example behind clouds or near the horizon. `meteor not fully inside the base picture`: a part of the meteor lies outside your picture. In a test with a very large panorama 21 of 67 were left out. `$run/compose/layer.json` has the list `meteors` with `placed` and `why` for each.
- Another job is running → `ask /api/job`, wait, or `send /api/stop "{}"` for a job that you started.
- When you are done: close the window you opened only if the person agrees; without a window end the process that you started (`kill`).
