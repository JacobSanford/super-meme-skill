# Worked examples

`MEME` stands for `"${CLAUDE_SKILL_DIR}/scripts/meme.py"`, `SID` for
`"${CLAUDE_SESSION_ID}"`, `WORK` for the `work_dir` from the context.

## 1. Caption supplied, template open

> /meme-maker When the temporary workaround becomes critical infrastructure.

Reading: the sentence is the caption (verbatim). Structure: unintended
consequence, resignation. Candidates: Gru's Plan (a plan with a flaw, but needs
four beats of new text), This Is Fine (denial; weaker fit), a weary reaction
image with the caption above (keeps the wording intact). The caption is one
beat, so a reaction image wins; Gru's Plan would require inventing steps.

```bash
"$MEME" discover search temporary permanent resignation weary
# Write WORK/texts.json: {"caption": "When the temporary workaround becomes critical infrastructure."}
"$MEME" render --template hide-the-pain-harold --texts WORK/texts.json --session SID
# Read the output image, then reply.
```

## 2. Situation described, caption needed

> /meme-maker Make a meme about a Kubernetes cluster that reports everything is
> healthy while nothing works.

Structure: denial during an obvious disaster. This Is Fine fits by convention.
Caption written by Claude: "All pods healthy. Nothing works."

```bash
"$MEME" render --template this-is-fine --texts WORK/texts.json --session SID
```

## 3. Template and slots specified

> /meme-maker Use Drake:
> Rejected: Maintaining documentation manually
> Preferred: Generating documentation nobody reads

`WORK/texts.json`:

```json
{"reject": "Maintaining documentation manually",
 "prefer": "Generating documentation nobody reads"}
```

```bash
"$MEME" render --template drake --texts WORK/texts.json --session SID
```

"Rejected:" and "Preferred:" are slot markers, so they stay out of the image.

## 4. Obscure reaction image

> /meme-maker Find an obscure reaction image for: "The meeting to discuss
> reducing the number of meetings."

Structure: bureaucratic absurdity, disbelief. Search online with abstract terms
("deadpan disbelief reaction image", "double take reaction"); the quoted
sentence stays out of the query. Pick a candidate, read its Know Your Meme
entry, fetch, view, render, register.

```bash
"$MEME" discover page --url https://knowyourmeme.com/memes/<slug>
"$MEME" fetch IMAGE_URL --page PAGE_URL --provider knowyourmeme
"$MEME" grid SHA --session SID          # Read the grid image
"$MEME" render --image SHA --layout caption-above --texts WORK/texts.json --session SID
"$MEME" registry add WORK/entry.yaml
```

If plain fetching is refused, use `"$MEME" browse PAGE_URL` and
`"$MEME" fetch IMAGE_URL --browser --page PAGE_URL`.

## 5. Several variants

> /meme-maker Give me three deadpan alternatives about production deployments
> on Friday afternoon.

Three different readings, three templates, three files: a macro ("One does not
simply / deploy on a Friday afternoon"), a denial reaction (This Is Fine with a
caption above), a self-inflicted escalation (Clown Applying Makeup, four steps).
Changing only font size or position does not count as a variant. Reply with one
`Created:` and `Template:` pair per file.

### A variant that needs words of its own

Caption supplied: "The deploy pipeline is green". Three alternatives take it
verbatim. A fourth strong candidate, "0 days without (Lenny, Simpsons)", has a
sign with a blank. Render the three, then ask:

> "0 days without" needs words for the sign. Use this?
> Sign: **0 days without** *a failed deploy* (my words)
> Caption above: **The deploy pipeline is green** (yours, unchanged)

Options: "Use it", "Skip this template". On "Use it", render and add it to the
gallery. Without an answer, the reply lists three images and the open question.

## 6. User's photograph

> /meme-maker Use this local photograph and place the caption above it without
> covering the image.

```bash
"$MEME" render --image /path/to/photo.jpg --layout caption-above --texts WORK/texts.json --session SID
```

The photograph is copied into the cache; the original file is never modified.
The output carries no EXIF data from it.

## 7. Custom placement on an unfamiliar image

```bash
"$MEME" grid SHA --session SID     # Read it; pick regions from the grid
```

`WORK/plan.json`:

```json
{
  "schema_version": 1,
  "source": {"sha256": "<SHA>"},
  "layers": [
    {"id": "sign", "text": "Deploys paused until Monday", "style": "comic",
     "region": {"x": 0.58, "y": 0.22, "w": 0.30, "h": 0.18}},
    {"id": "person", "text": "Me, at 16:55", "style": "label",
     "region": {"x": 0.08, "y": 0.70, "w": 0.34, "h": 0.16}}
  ],
  "protected": [{"id": "face", "x": 0.14, "y": 0.18, "w": 0.2, "h": 0.3}]
}
```

```bash
"$MEME" render WORK/plan.json --session SID --debug
```

## 8. Revisions

> Make the text smaller.

```bash
"$MEME" last --session SID       # find the sidecar
# Read the sidecar, copy its "plan", lower max_font_size, save as WORK/rev.json
"$MEME" render WORK/rev.json --session SID
```

> Keep the caption but use another meme.

Reuse the texts with another template. Slot names differ between templates, so
map them: a single `caption` stays a single caption.

> Change only the bottom caption.

Edit that one layer's `text` in the plan; leave everything else untouched.

## Evaluation prompts

`tests/evals/prompts.yaml` lists prompts with acceptable and unacceptable
template choices, including cases where the most popular meme is the wrong one.
