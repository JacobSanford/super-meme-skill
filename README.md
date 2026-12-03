# meme-maker

[![test](https://github.com/JacobSanford/super-meme-skill/actions/workflows/test.yml/badge.svg)](https://github.com/JacobSanford/super-meme-skill/actions/workflows/test.yml)

A Claude Code skill that turns a sentence into a meme. Claude picks an existing
meme or reaction image that fits the joke; a local Python renderer sets the
caption, checks the layout and saves the file.

```text
> /meme-maker:meme-maker When the temporary workaround becomes critical infrastructure.

Created: /home/you/Pictures/Memes/20261202-091530-hide-the-pain-harold-when-the-temporary.png

Template: Hide the Pain Harold
```

## Requirements

- Claude Code (tested with 2.1.335)
- Python 3.10 or newer
- Network access on first run, to install Pillow, PyYAML, jsonschema and
  fontTools into a private environment under `~/.cache/meme-maker/venv`.
  [`uv`](https://docs.astral.sh/uv/) is used when present, `venv` and `pip`
  otherwise. The system Python is left untouched.
- Linux. macOS and Windows paths are implemented and untested.

## Install

In Claude Code:

```text
/plugin marketplace add JacobSanford/super-meme-skill
/plugin install meme-maker@super-meme-skill
```

Manual install from a clone:

```bash
git clone https://github.com/JacobSanford/super-meme-skill.git ~/src/super-meme-skill
ln -s ~/src/super-meme-skill/skills/meme-maker ~/.claude/skills/meme-maker
```

A manual install is invoked as `/meme-maker`. Use one install method; both
together load the skill twice.

Optional: a headless browser for image hosts that refuse plain HTTP clients
(Playwright plus Chromium, about 300 MB). Ask Claude to "set up the meme-maker
browser provider", or run `scripts/meme.py setup browser` from a clone.

## Use

Type `/meme-maker:meme-maker <request>`, or ask Claude for a meme.

```text
/meme-maker:meme-maker A Kubernetes cluster that reports everything is healthy while nothing works.

/meme-maker:meme-maker Use Drake:
Rejected: Maintaining documentation manually
Preferred: Generating documentation nobody reads

/meme-maker:meme-maker Find an obscure reaction image for "the meeting to discuss reducing meetings".

/meme-maker:meme-maker Use this photo and put the caption above it: ~/Pictures/cat.jpg
```

Each request renders four alternatives, each with a different template or
reading of the joke. At least one uses a template found online, which is then
added to your local registry. The results open on a local page in Chrome: click
an image or press its number to copy it, or drag it out to save the file.

Follow-ups in plain language revise the last result: "make the text smaller",
"move the caption above the image", "same caption, another meme". Options
work the same way: "just one", "offline", "let me pick", "as JPEG",
"no metadata", "save to ~/Desktop".

## Settings

Ask Claude to make a preference permanent ("always give me one image"), or edit
`~/.config/meme-maker/config.yaml`. Every key and its default is in
[`assets/default-config.yaml`](skills/meme-maker/assets/default-config.yaml).
Common ones:

| Key | Default | Effect |
|---|---|---|
| `preferences.variants` | `4` | Images per request |
| `preferences.wildcard` | `true` | With three or more images, one is an unexpected pick |
| `discovery.novelty_days` | `30` | Window for counting template use; recently used templates rank lower |
| `preferences.gallery` | `variants` | Open the page: `never`, `variants`, `always` |
| `viewer.browser` | `chrome` | `chrome`, `default`, or a browser such as `firefox` |
| `output.directory` | `~/Pictures/Memes` | Where images are saved |
| `output.format` | `png` | `png` or `jpeg` |
| `network.offline` | `false` | Use only the registry and cache |

## Privacy and sources

Everything renders locally, and nothing is uploaded. Claude searches the web
with meme names and abstract concepts and keeps private caption text out of
the queries. Online
discovery uses Imgflip's public `get_memes` endpoint, Know Your Meme pages and
the image hosts a template lives on. You are responsible for following those
sites' terms. Set `network.offline` to `true` to stay off the network.

Meme images are third-party material with unknown licensing. This repository
contains none; each output records where its source came from. Check the
rights before you publish a result.

## Limitations

- Stills by default. Ask for "a GIF" or "an animated one" to get animated
  output: GIF and WebP sources work everywhere; MP4 and WebM sources, clips and
  MP4 output need `ffmpeg` on PATH or Docker (`meme.py setup ffmpeg`).
- No colour emoji, complex-script shaping, right-to-left text, or rotated text.
- Discovery quality depends on the web tools available in your Claude session.

## More

- [Design, security model, tests and troubleshooting](skills/meme-maker/README.md)
- [`SKILL.md`](skills/meme-maker/SKILL.md), the instructions Claude follows

## Licence

MIT, © 2026 Jacob Sanford. Bundled fonts (Anton, Lato, Comic Neue, PT Serif)
are under the SIL Open Font License 1.1.
