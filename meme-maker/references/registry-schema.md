# Template registry

Two layers:

- **Seed**: `assets/seed-registry.yaml`, read-only, ships with the skill.
- **User**: `$XDG_DATA_HOME/meme-maker/registry.yaml`, holds additions,
  corrections and removals. It is layered over the seed, so skill updates and
  local edits coexist.

No images are stored in either file. Images live in the cache, addressed by
SHA-256. JSON Schema: `schemas/template.schema.json`.

## Entry fields

| Field | Meaning |
|---|---|
| `id` | Stable lowercase hyphenated identifier |
| `name`, `aliases` | Canonical title and other titles people use |
| `description` | What the image shows and what the meme means |
| `use_cases`, `avoid` | Conventional uses, and uses that misfire |
| `humour`, `tone` | Categories from humour-analysis.md; typical tone |
| `era` | Approximate period, as text |
| `composition_type` | `macro`, `reaction`, `comparison`, `multi-panel`, `labels`, `comic`, `poster`, `other` |
| `sources` | `image_url`, `page_url`, `provider`, `alternates` (other image URLs) |
| `attribution`, `license` | Known creator or origin; licence or `unknown` |
| `dimensions` | `width`, `height`, `aspect_ratio` of the reference image |
| `typography` | Preferred text style and conventions |
| `layouts` | Reusable placements (below) |
| `last_retrieved`, `cached_image` | Date and hash of the last successful download |
| `imgflip_id`, `notes` | Cross-reference and free text |

## Layouts

```yaml
layouts:
  - id: default
    status: validated          # or provisional
    image_sha256: 09dd…7926    # the exact file this was checked on
    aspect_ratio: 1.0
    type: comparison
    order: [reject, prefer]    # reading order
    canvas: {extend: {top: auto}}   # optional
    regions:
      reject: {x: 0.52, y: 0.03, w: 0.46, h: 0.44, style: caption, hint: the refused option}
      prefer: {x: 0.52, y: 0.53, w: 0.46, h: 0.44, style: caption, hint: the embraced option}
    protected:
      - {id: face, x: 0.1, y: 0.1, w: 0.2, h: 0.3}
```

Regions use normalized coordinates and accept every layer field from
composition.md except `id` and `text`.

**Status.** `provisional` means estimated. `validated` means a render on the
bound image was viewed and judged correct; it requires `image_sha256`.

**Binding.** A layout applies with full confidence only to the image whose hash
it carries. On another file with the same aspect ratio (within 2 %) it is used
and reported as `provisional`, because another crop of the same shape can place
things differently. With a different shape it is refused: inspect the image with
`grid` and write a plan.

## Provenance of fields

Each field in the user layer is tagged `user` or `auto` under `_provenance`.

- `registry set` and `--user` mark fields as the user's explicit corrections.
- `registry add`, `registry layout` and download bookkeeping write `auto` values.
- An `auto` write skips fields tagged `user` and reports them under `skipped`.
  `--force` overrides this and needs the user's go-ahead.

## Commands

```bash
"$MEME" registry list [--ids]          # every template, with meaning fields
"$MEME" registry search WORDS          # ranked by word overlap
"$MEME" registry show ID               # full entry (id, name or alias)
"$MEME" registry add FILE [--user]     # add or update from YAML or JSON
"$MEME" registry set ID FIELD VALUE    # user correction; VALUE is YAML
"$MEME" registry layout ID FILE [--status validated] [--user]
"$MEME" registry remove ID             # seed entries are hidden, user entries deleted
"$MEME" registry refresh ID            # download the image again
"$MEME" registry path                  # file locations
```

Writing to a removed seed entry restores it. The user file is plain YAML and
can be edited by hand.

## Workflow for Claude

1. New template rendered successfully: `registry add` an entry with meaning
   fields and sources. Give it a layout with `status: provisional` when you
   placed regions by eye.
2. Result viewed and correct: write the layout with the image hash and run
   `registry layout ID FILE --status validated`.
3. User corrects something ("that meme means X", "the label belongs lower"):
   apply it with `registry set` or `registry layout --user`.
