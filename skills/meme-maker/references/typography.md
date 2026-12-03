# Typography

## Styles

| Style | Font chain (default) | Look | Use for |
|---|---|---|---|
| `macro` | Impact when installed, then Anton | White, black outline, upper case | Classic top/bottom image macros |
| `caption` | Lato Bold | Dark, sentence case, no outline | Captions on white bands and blank panel cells |
| `label` | Lato Bold | White with black outline | Labels placed on people and objects |
| `comic` | Comic Neue Bold | Dark, sentence case | Speech bubbles, signs, flip charts |
| `poster-title` | PT Serif | White serif | Demotivational title |
| `poster-subtitle` | Lato Regular | White | Demotivational subtitle |
| `plain` | Lato Regular | Dark | Small print, attributions |

Match the style to the template's convention. Outlined upper-case lettering
suits old image macros; templates since about 2016 use sentence-case text, either
outlined on the image (`label`) or dark on a white band (`caption`). A set of
variants that all share one lettering style looks machine-made, whichever style
it is.

## Case

The renderer changes case only through `transform`. The `macro` style defaults
to `transform: "upper"`, the convention for that format; the stored caption
keeps the user's casing. Set `"transform": "none"` when the user's casing is
deliberate (a product label, mocking alternating case, "iPhone").
All other styles leave case alone.

## Fonts

Bundled, under the SIL Open Font License (licence texts in `assets/fonts/`):
`anton`, `lato-bold`, `lato-regular`, `comic-neue-bold`, `pt-serif`.

A layer's `font` accepts a bundled alias, the file stem of an installed font
(`impact`, `arialblack`, `dejavusans-bold`) or an absolute path to a `.ttf`,
`.otf` or `.ttc` file. `"$MEME" fonts` lists what each style resolves to.

Impact is proprietary and ships with Windows and macOS. On Linux, install it
through your distribution's Microsoft core fonts package, or copy `impact.ttf`
into `~/.local/share/fonts/`. Anton is the bundled stand-in and is visually
close.

Per-style chains and extra font directories are settings:

```bash
"$MEME" config set fonts.macro "[impact, anton]"
"$MEME" config set fonts.search_paths "[~/fonts]"
```

## Coverage and fallback

Before drawing, the renderer checks each caption against the font's character
map. It uses the first font in the chain (style fonts, then `fonts.fallback`)
that covers every character. A substitution produces a `font_fallback` warning.
When no font covers a character, validation fails with `missing_glyphs` and
lists the characters; the user can install a covering font (for example a Noto
family) and add its file stem to `fonts.fallback`.

Limits:

- One font per caption. Mixed-script captions need a single font covering all
  of it.
- Colour emoji are unsupported.
- Text is laid out with Pillow's basic engine for identical results on every
  machine. Scripts that need shaping or right-to-left layout (Arabic, Hebrew,
  Devanagari and similar) render incorrectly.
- Rotated text is unsupported; tilted signs get level text.

## Legibility

- Minimum size: `validation.min_font_fraction` of `ref`, at least
  `validation.min_font_px` pixels.
- Text over a photograph needs an outline (`stroke`), a `background` block or a
  `shadow`. Text on a flat band needs none.
- A `low_contrast` warning means the fill is close to the pixels under it.
- Line spacing near 1.0 suits tight macro lettering; 1.1 to 1.15 suits
  sentence-case captions.
- Explicit line breaks (`\n`) in the caption are kept.
