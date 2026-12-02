# meme-maker

A Claude Code skill that turns an ordinary sentence into a meme. Claude picks an
existing meme or reaction image that fits the joke, and a local Python renderer
composes the caption and saves the file. It uses existing imagery only; it
contains no image generator.

```text
/meme-maker When the temporary workaround becomes critical infrastructure.

Created: /home/you/Pictures/Memes/20261202-091530-hide-the-pain-harold-when-the-temporary.png

Template: Hide the Pain Harold
```

## Install

Requirements: Python 3.10 or newer. [`uv`](https://docs.astral.sh/uv/) is used
when present; plain `venv` and `pip` otherwise.

```bash
git clone <this repository> ~/src/super-meme-skill
ln -s ~/src/super-meme-skill/meme-maker ~/.claude/skills/meme-maker
```

For one project only, link into `<project>/.claude/skills/meme-maker`.

The first command creates a private environment in
`$XDG_CACHE_HOME/meme-maker/venv` and installs Pillow, PyYAML, jsonschema and
fontTools into it. That step needs network access once. The system Python stays
untouched, and the skill directory receives no files at run time.

Optional browser provider for sites that refuse plain HTTP clients:

```bash
~/.claude/skills/meme-maker/scripts/meme.py setup browser
```

This installs Playwright into the private environment and downloads Chromium to
Playwright's own cache (about 300 MB).

## Use

Explicitly, with `/meme-maker <request>`, or by asking Claude for a meme.

```text
/meme-maker Make a meme about a Kubernetes cluster that reports everything is healthy while nothing works.

/meme-maker Use Drake:
Rejected: Maintaining documentation manually
Preferred: Generating documentation nobody reads

/meme-maker Find an obscure reaction image for: "The meeting to discuss reducing the number of meetings."

/meme-maker Give me three deadpan alternatives about production deployments on Friday afternoon.

/meme-maker Use this local photograph and place the caption above it without covering the image.
```

Follow-ups work in plain language: "make the text smaller", "move the caption
above the image", "same caption, another meme", "change only the bottom caption".

Each request renders four alternatives, each with a different template or
reading. At least one uses a template found online that the registry lacks, and
that template is added to the registry. The alternatives open on a local gallery
page in a new Chrome tab. Click an image, or press its number, to copy it to the
clipboard; drag it out to get a file with its real name. Earlier memes appear
below the new ones. `meme.py gallery` reopens the page for the session's latest
results. Ask for "just one" to get a single image. To change the defaults:

```bash
meme.py config set preferences.variants 1     # one image per request
meme.py config set preferences.gallery always # page even for a single image
meme.py config set viewer.browser default     # system default browser
meme.py config set viewer.history 0           # no earlier memes on the page
meme.py config set discovery.fresh_variants 0 # every variant may come from the registry
```

Options are spoken, e.g. "offline", "let me pick", "as JPEG", "no metadata",
"save to ~/Desktop". `SKILL.md` maps them to behaviour.

### Direct command-line use

```bash
M=~/.claude/skills/meme-maker/scripts/meme.py
$M registry list --ids
$M render --template drake --text "reject=Tabs" --text "prefer=Spaces"
$M render --image photo.jpg --layout caption-above --text "caption=Monday."
$M regenerate ~/Pictures/Memes/some-meme.png.json
$M --help
```

## Where things live

| What | Default (Linux) | Override |
|---|---|---|
| Output images and sidecars | `~/Pictures/Memes/` | `output.directory`, `--output` |
| Settings | `$XDG_CONFIG_HOME/meme-maker/config.yaml` | |
| Registry additions | `$XDG_DATA_HOME/meme-maker/registry.yaml` | |
| Image cache, environment | `$XDG_CACHE_HOME/meme-maker/` | |
| Session history, drafts, work files | `$XDG_STATE_HOME/meme-maker/` | |

Unset XDG variables fall back to `~/.config`, `~/.local/share`, `~/.cache` and
`~/.local/state`. macOS uses `~/Library/Application Support/meme-maker` and
`~/Library/Caches/meme-maker`; Windows uses `%APPDATA%` and `%LOCALAPPDATA%`.
`MEME_MAKER_HOME=/some/dir` puts everything under one directory.

Settings and their defaults are documented in `assets/default-config.yaml`.
Change one with `meme.py config set KEY VALUE`, for example:

```bash
$M config set output.format jpeg
$M config set preferences.tone deadpan
$M config set metadata.enabled false
$M config set network.offline true      # or MEME_MAKER_OFFLINE=1, or --offline
```

## Architecture

| Layer | Who | Responsibilities |
|---|---|---|
| Reasoning | Claude, guided by `SKILL.md` and `references/` | Intent, humour analysis, discovery, candidate choice, viewing images, composition plan, visual check, revisions |
| Execution | `scripts/meme.py` and `scripts/memelib/` | Safe downloads, image validation, cache, registry, text measurement and fitting, rendering, geometric validation, output files, sidecars |

The interface between them is a JSON composition plan
(`schemas/composition.schema.json`). The renderer needs no knowledge of the joke.

```
scripts/meme.py            command line and environment bootstrap
scripts/memelib/
  download.py              HTTP(S) client with address checks and pinned connections
  cache.py                 image validation, content-addressed cache, perceptual hash
  discover.py              registry search, Imgflip catalogue, image candidates from HTML
  browser.py               optional Playwright provider
  registry.py              seed and user registry layers, field provenance, layout matching
  plan.py                  generic layouts, plan construction
  fonts.py                 font lookup, glyph coverage, fallback
  render.py                geometry, wrapping, fitting, drawing, grid and debug overlays
  validate.py              plan schema, layout checks, output check
  output.py                filenames, sidecars, session history
  gallery.py               self-contained local page with copy buttons
assets/                    default settings, seed registry, bundled fonts
schemas/                   JSON Schemas for plans and registry entries
references/                detailed instructions Claude loads on demand
tests/                     pytest suite, live tests, evaluation prompts
```

### Decisions

- **Plain files.** Registry in YAML, cache index and sidecars in JSON. The
  registry holds tens to hundreds of entries; a database would add nothing.
- **Seed plus user layer.** The seed registry is read-only, and local changes
  carry per-field provenance (`user` or `auto`), which is how explicit
  corrections survive automatic updates and skill upgrades.
- **Layouts bound to images.** A layout is trusted only on the image hash it was
  checked against; on the same shape it is provisional; on another shape it is
  refused.
- **Private environment.** Dependencies install into the cache directory on
  first run. `meme.py` re-executes itself inside it.
- **Direct connections with pinned addresses.** The downloader resolves a host
  once, checks every address, and connects to the checked address. Each redirect
  hop repeats the checks.
- **Basic text layout.** Pillow's basic engine gives identical measurements on
  every machine, at the cost of complex-script shaping.
- **Sizes relative to the image.** Font sizes and padding are fractions of the
  geometric mean of image width and height, so plans survive rescaling.
- **Failed renders write drafts only.** A plan with validation errors produces a
  draft overlay in the state directory and leaves the output directory alone.

### Dependencies

| Package | Purpose | Licence |
|---|---|---|
| Pillow | Decoding, drawing, encoding | MIT-CMU |
| PyYAML | Settings and registry files | MIT |
| jsonschema | Plan and registry validation | MIT |
| fontTools | Glyph coverage lookup | MIT |
| Playwright (optional) | Browser provider | Apache-2.0 |

Bundled fonts (SIL Open Font License 1.1, texts in `assets/fonts/`): Anton,
Lato, Comic Neue, PT Serif.

External services, all optional and unauthenticated: the Imgflip `get_memes`
endpoint, Know Your Meme pages, and whatever image hosts a chosen template
lives on. No paid API is used and no credential is stored.

The OpenClaw `meme-maker` skill was reviewed for ideas (normalized caption
boxes, no bundled images). No code was copied from it.

## Security

- Only `http` and `https`; URLs with embedded credentials are refused.
- Private, loopback, link-local, multicast and reserved addresses are refused
  by default, for the first request and for every redirect hop.
- Timeouts, bounded retries, `Retry-After` handling, a download size limit.
- File signatures decide the format: JPEG, PNG, GIF and WebP. SVG and anything
  else is refused. Decoded size is capped before pixels are allocated.
- Output images are re-encoded from pixels and carry no source metadata.
- Captions reach the renderer through JSON files, never through shell text.
- Writes are atomic; output names are claimed with exclusive creation.
- Retrieved pages, alt text and metadata are treated as data.

The Playwright route checks every request's destination before it leaves, and
the browser then resolves the name itself, so the pinned-address guarantee
applies to the plain downloader only. HTTP proxies from the environment are
ignored by the plain downloader.

## Tests

```bash
cd meme-maker
uv run --no-project --with pillow --with pyyaml --with jsonschema \
  --with fonttools --with pytest pytest            # unit tests, no network
uv run --no-project --with pillow --with pyyaml --with jsonschema \
  --with fonttools --with pytest pytest -m live    # real Imgflip requests
```

Unit tests use generated images and a loopback HTTP server. Each test runs with
its own `MEME_MAKER_HOME`.

`tests/evals/prompts.yaml` holds skill-level evaluation prompts with acceptable
and unacceptable template choices. Judge them by reading Claude's choice and
viewing the image; a file being produced is insufficient evidence of success.

## Reproducibility

Each image gets a sidecar (`<image>.json`) with the plan, source hash and
provenance, fonts and their hashes, measured layout, validation results and
library versions. `meme.py regenerate SIDECAR` renders it again and reports
whether the pixels are identical. Identical output needs the same source image,
font files, Pillow and FreeType versions. `--no-metadata` or
`metadata.enabled: false` turns sidecars and session history off.

## Limitations

- Static images only. Animated GIFs are detected; a single frame is used only
  after the user agrees.
- No rotated or curved text.
- No colour emoji, no complex-script shaping, no right-to-left layout.
- One font per caption.
- Protected regions are declared by Claude from viewing the image; there is no
  face detector or OCR.
- Seed layouts marked `provisional` are estimates until viewed.
- Meme source images are third-party material with unknown licensing. The skill
  records provenance and makes no licensing claim. Check before publishing.
- Tested on Linux. macOS and Windows paths are implemented and untested.
- Discovery quality depends on the web tools present in the Claude session.

Evaluated and left out: OCR for detecting old captions, face detection, local
semantic search (the registry is small enough to read whole), contact sheets,
animated output.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "could not prepare the environment" | The first run needs network access. Check `uv` or `python3 -m venv` works, then retry. |
| Dependencies missing after a Python upgrade | Delete `$XDG_CACHE_HOME/meme-maker/venv` and run any command. |
| `unsafe_url` on an internal host | Private addresses are refused. Download the file yourself and use `import`, or set `network.allow_private_addresses true`. |
| HTTP 403 from an image host | `meme.py setup browser`, then `fetch URL --browser --page PAGE`. |
| Chromium fails to start | Run `~/.cache/meme-maker/venv/bin/python -m playwright install-deps chromium` (asks for sudo), or use Claude in Chrome. |
| Lettering looks unlike Impact | Install Impact (see `references/typography.md`); Anton is the bundled stand-in. |
| `missing_glyphs` | Install a font that covers the script and add its file stem to `fonts.fallback`. |
| `text_overflow` | The caption is too long for the region; use a canvas extension or another template. |
| Skill absent from `/` menu | Check the symlink target contains `SKILL.md`; run `/reload-skills`. |
| Stale Imgflip list | `meme.py discover imgflip --refresh`. |

## Licence

MIT for the skill's code and documentation (see `LICENSE`). Fonts under the SIL
Open Font License. No meme images are distributed.
