# Composition plans

A plan is a JSON object that tells the renderer where each caption goes. The
renderer never interprets the joke. Schema: `schemas/composition.schema.json`.

## Fast paths

```bash
# Registry template with a layout
"$MEME" render --template drake-hotline-bling --texts texts.json

# Any image with a generic layout
"$MEME" render --image SHA_OR_PATH --layout caption-above --texts texts.json

# Print the plan without rendering, to edit it
"$MEME" plan --template grus-plan --texts texts.json
```

`texts.json` maps region names to captions: `{"reject": "…", "prefer": "…"}`.
`"$MEME" registry show ID` lists a template's region names and hints.

Generic layouts:

| Layout | Regions | Use |
|---|---|---|
| `macro` | `top`, `bottom` | Classic image macro, outlined upper-case lettering |
| `overlay-top` | `caption` | Outlined sentence-case caption on a calm area at the top of the image |
| `overlay-bottom` | `caption` | Same, at the bottom |
| `caption-above` | `caption` | White band above the image, sized to the text |
| `caption-below` | `caption` | Same, band below |
| `demotivational` | `title`, `subtitle` | Black poster frame, serif title |

## Full plan

```json
{
  "schema_version": 1,
  "template_id": "distracted-boyfriend",
  "source": {"sha256": "4b49…3796"},
  "canvas": {"extend": {"top": 0, "bottom": 0}, "background": "#ffffff"},
  "layers": [
    {"id": "temptation", "text": "Rewriting it in Rust", "style": "label",
     "region": {"x": 0.12, "y": 0.60, "w": 0.33, "h": 0.26}},
    {"id": "subject", "text": "The team", "style": "label",
     "region": {"x": 0.49, "y": 0.47, "w": 0.25, "h": 0.24}}
  ],
  "protected": [
    {"id": "face-subject", "x": 0.50, "y": 0.13, "w": 0.13, "h": 0.26}
  ],
  "output": {"format": "png"}
}
```

### Coordinates

Every region is `{x, y, w, h}` with values from 0 to 1, measured from the top
left of its coordinate space (`space`, default `image`):

| space | Rectangle |
|---|---|
| `image` | the source image |
| `canvas` | the whole output, including extensions |
| `top`, `bottom`, `left`, `right` | the band that `canvas.extend` added on that side |

Run `"$MEME" grid SHA` and Read the result: it shows the image with a labelled
0.0-1.0 grid. Read region corners off the grid.

Sizes (`max_font_size`, `min_font_size`, `font_size`, `padding`, border widths)
are fractions of `ref`, the geometric mean of the image's width and height.
Stroke width, shadow offsets and background padding are fractions of the font
size.

### Canvas

- `extend`: bands around the image. `top` and `bottom` are fractions of the
  image height, `left` and `right` of its width. `"auto"` (top or bottom) sizes
  the band to its text.
- `background`: band colour.
- `image_border`: `{color, width, gap}` draws a frame around the image.
- `scale`: explicit resize factor, for high-resolution output.
- The source aspect ratio is always preserved. Canvases above
  `output.max_dimension` scale down; small sources scale up to
  `output.min_dimension`.

### Layers

| Field | Meaning |
|---|---|
| `id`, `text` | Label and caption wording (verbatim) |
| `space`, `region` | Where the text may go |
| `style` | Preset: `macro`, `caption`, `label`, `comic`, `poster-title`, `poster-subtitle`, `plain` |
| `font` | Font override (see typography.md) |
| `fill`, `stroke {color, width}`, `shadow {color, dx, dy, blur, opacity}` | Lettering |
| `background {color, opacity, padding, radius}` | Block behind the text |
| `align`, `valign` | `left/center/right`, `top/middle/bottom` |
| `max_font_size`, `min_font_size`, `font_size` | Automatic fit range, or a fixed size |
| `line_spacing`, `padding` | Line height multiplier, inner margin |
| `transform` | `upper`, `lower`, `none`: presentation only |

The renderer finds the largest font size at which the measured ink box of the
wrapped text fits the padded region, then balances line lengths.

### Protected regions

List areas that must stay visible: faces, hands and gestures, key objects, text
that belongs to the image, the detail the punchline depends on. Validation fails
when a caption touches one. Declare them for every hand-made plan that puts text
on the image.

### Animated output

`"output": {"animated": true}` (CLI `--animated`) draws the captions on every
frame of a GIF, WebP, MP4 or WebM source. Fields:

- `output.format`: `gif` (default, from `animation.format`), `webp` or `mp4`.
- `source.clip`: `{"start": 1.5, "end": 4}` in seconds (CLI `--clip 1.5-4`).
- `canvas.max_dimension`: longest side; `animation.max_dimension` (640) applies
  by default. Animated canvases keep the source size and never scale up.

Layout is fitted once and is identical in every frame. The reported contrast is
the weakest of any frame. GIF and WebP sources keep their frame timing; video
sources are sampled at `animation.fps`. MP4 output plays unevenly timed frames
at their mean duration. The result JSON adds `frames`, `duration_ms`, `bytes`,
`decoder`, `encoder` and a `preview` sheet of sampled frames.

## Choosing a composition

| Type | Placement |
|---|---|
| Classic macro | `macro` layout. Top and bottom lines, upper case, outlined. |
| Reaction image | `overlay-top` or `overlay-bottom` when the grid shows a calm area there (sky, wall, floor, blur) clear of faces and hands. `caption-above` or `caption-below` when the caption would cover a face, a hand or the detail the joke depends on, or when it runs past about three lines. |
| Comparison, multi-panel | One region per blank cell, in reading order. Style `caption`. |
| Object labelling | Style `label` on torsos or objects. One label per subject, close enough that the pairing is obvious, faces protected. |
| Comic, dialogue | Regions inside existing blank areas (bubbles, signs, boards). Style `comic`. Left to right, top to bottom. |
| Demotivational | `demotivational` layout. Short title, optional subtitle. |
| Unknown image | View the grid. Put the text on a calm area of the image when one exists; use a band when the frame is busy edge to edge. |

Across the variants of one request, vary the caption style as well as the
template: at most half of them use a white band, unless the user asked for that
style or `preferences.style` sets one. Each image still gets a style that suits
it; when every candidate needs a band, pick other candidates for some slots.

When a caption will not fit: try another valid region, extend the canvas, choose
another template, and only then ask the user about shortening.

## Validation results

`render` exits with status 2 and writes nothing to the output directory when an
error is present. The JSON has `errors`, `warnings` and a `draft` image with
regions (blue), ink boxes (green) and protected areas (red).

| Code | Kind | Meaning |
|---|---|---|
| `invalid_plan` | error | Schema problem or a region outside its space |
| `text_overflow` | error | Text cannot fit at the minimum size |
| `outside_canvas` | error | Text leaves the canvas |
| `layers_overlap` | error | Two captions intersect |
| `protected_overlap` | error | A caption covers a protected region |
| `font_too_small` | error | Fixed size below the legibility minimum |
| `missing_glyphs` | error | No available font has these characters |
| `animated_source` | error | Moving source in a still render without an accepted `source.frame` |
| `static_source` | error | `output.animated` with a single-frame source |
| `animation_too_large` | error | Frame count, length or total pixels above the `animation` limits |
| `ffmpeg_unavailable`, `ffmpeg_failed` | error | Video source without a working ffmpeg |
| `invalid_dimensions`, `output_corrupt` | error | Canvas or written file is unusable |
| `excess_margin` | warning | Text is small inside a large region |
| `low_contrast` | warning | Fill is close to the pixels beneath it |
| `font_fallback` | warning | Another font replaced the requested one |

`--debug` writes the overlay for a passing render too.

## Visual check

After a successful render, Read the output and judge: legibility at a glance,
contrast, balance, captions on the right panels and subjects, nothing important
covered, typography suited to the template, the joke intact. Correct at most
three times, and only for real defects.

## Revising

`"$MEME" last` lists this session's results. Each sidecar holds the full `plan`.
Edit the plan and render it again:

| Request | Edit |
|---|---|
| Make the text smaller | lower `max_font_size`, or set `font_size` |
| Put the caption on the image | drop `canvas.extend`, set layer `space` to `image`, style `label`, region on a calm area |
| Move the caption above the image | set `canvas.extend.top` to `"auto"`, layer `space` to `top`, region to the full band |
| Change only the bottom caption | replace that layer's `text` |
| Same caption, another meme | new template, same texts |
| Classic 2010 look | `macro` style, top and bottom regions |
| Three alternatives | three plans with different templates or readings |

`"$MEME" regenerate SIDECAR` renders a sidecar's plan unchanged and reports
whether the pixels match the original. Exact reproduction needs the same source
image, font files, Pillow and FreeType versions.
