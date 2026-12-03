# Discovery and retrieval

`MEME` stands for `"${CLAUDE_SKILL_DIR}/scripts/meme.py"`.

## Providers and fallback order

Use the first provider that yields a strong candidate; move down when one fails
or the candidates are weak. `"$MEME" discover providers` shows which script-side
providers work right now.

| Order | Provider | How | Gives |
|---|---|---|---|
| 1 | Registry and cache | `"$MEME" discover search WORDS`, `"$MEME" registry list` | Meaning, use cases, layouts, cached images. Works offline. |
| 2 | Imgflip catalogue | `"$MEME" discover imgflip [WORDS]` | The 100 most popular templates: name, image URL, size, box count. No meaning, no coordinates. |
| 3 | Know Your Meme | WebSearch `site:knowyourmeme.com <concept>`, then `"$MEME" discover page --url URL` | Origin, meaning, spread, example images. |
| 4 | Web search | WebSearch or WebFetch with terms from humour-analysis.md | Lesser-known reaction images and blank templates. |
| 5 | Playwright | `"$MEME" browse URL` then `"$MEME" fetch IMG_URL --browser --page URL` | Pages that refuse plain HTTP clients. Needs `"$MEME" setup browser` once. |
| 6 | Claude in Chrome or another browser tool | The session's browser tools, when present | Same as 5, in the user's browser. Save page HTML and pass it to `discover page --html FILE --url BASE`. |
| - | User-supplied | `"$MEME" import PATH`, `"$MEME" fetch URL` | The user's own image. Skip discovery. |

The `discovery.providers` setting lists the providers the user allows. Skip any
provider missing from that list. When a tool is absent from the session
(no WebSearch, no browser), say which capability was unavailable and continue
with the others.

Sessions differ. Check which web tools exist before planning around them.

### Adding a provider

Script-side providers are functions in `scripts/memelib/discover.py` that return
plain dictionaries and take the shared download `Policy`. A provider that needs a
key reads it from an environment variable at call time and never writes it to
the registry, sidecars or logs. Add its label to `discovery.providers`.

## Search strategy

1. Search the registry with concept words from the humour analysis:
   `"$MEME" discover search plan backfires noticed too late`.
2. `"$MEME" registry list` prints every template with its description, use cases
   and `avoid` list. The registry is small; read it and reason about fit.
3. Search online when candidates are weak, the request is unusual, or the user
   wants something new or obscure. For requests with several variants, also
   search online for `discovery.fresh_variants` of them even when the registry
   matches well, and pick templates absent from the registry. In the Imgflip
   catalogue, compare `discover imgflip` with `registry list --ids` to find
   them. Combine:
   - meme names and aliases
   - the comedic concept ("feigned calm", "double take")
   - reaction vocabulary ("reaction image", "side eye", "stare")
   - the source film or programme
   - "blank template", "uncaptioned", "original image", "no text"
4. Keep private text out of queries. Search "meeting about meetings reaction
   image", never the user's sentence with a colleague's or product's label in it.

`discover search` ranks by word overlap. It is a retrieval aid. The choice of
template rests on your reading of meaning and convention.

## Evaluating candidates

Weigh three to eight candidates for open-ended requests; fewer when the user
specified the template or a registry entry is an obvious fit.

| Weight (default) | Criterion | Kind |
|---|---|---|
| 35 % | Comedic and semantic fit | judgement |
| 20 % | Conventional usage matches the joke | judgement, checked against sources |
| 15 % | Composition suits the caption's length and slots | judgement, partly measured (box count, size) |
| 10 % | Recognizability for the audience | judgement |
| 10 % | Source image quality | measured (dimensions, format) plus viewing |
| 10 % | Novelty for this user | measured: `recent_templates` in the context |

`recent_templates` lists each template rendered in the last
`discovery.novelty_days` days with `uses` and `last_used`
(`"$MEME" usage --days N` shows any window). A template absent from the list
scores full novelty; one use scores half; three or more score zero. A template
the user requested by name is exempt.

The weights come from `ranking_weights` in the context. Scores are a reasoning
aid: they are heuristic, and only size, format, hash and box count are measured.
An obscure template with an excellent fit beats a famous one with a weak fit.

Reject a candidate when:

- its conventional meaning contradicts the joke
- the caption cannot fit without covering faces, hands or the punchline detail
- no usable uncaptioned image can be retrieved
- it depends on context the audience is unlikely to share

Two readings both strong and different: render both when variants were
requested, otherwise ask which the user means. In `--choose` mode list each
candidate with one line on why it fits, then wait.

## Choosing the image file

Prefer the canonical, uncaptioned version. Check, by viewing:

- right subject and right variant of the meme
- no caption from an earlier use (unless the text is part of the template, like
  the "This is fine" speech bubble)
- familiar crop and panel arrangement; the well-known crop beats a larger odd one
- resolution adequate (at least about 400 px on the short side)
- compression artifacts and watermarks

Thumbnails from search results are previews. Fetch the full image from its page.
Leave watermarks, signatures and attribution marks in place.

`fetch` reports `similar_to` when the perceptual hash matches a cached image;
reuse the cached one unless the new copy is clearly better.

For `--original`, trace the source: the Know Your Meme "Origin" section, the
film or episode still, the stock photograph. Stop at any login, paywall or
access control and use another legitimate source.

## Animated images

`fetch` flags `animated: true` for GIF, animated WebP, MP4 and WebM. For a
still request, ask the user whether a static frame is acceptable, then set
`source.frame` in the plan.

When the user asked for an animated result, look for a moving source:

- Know Your Meme entries often embed the original GIF; `discover page` lists it.
- Imgflip GIF templates: `https://imgflip.com/gif-templates`.
- Tenor and Giphy pages: run `"$MEME" discover page --url PAGE_URL` (or `browse`
  for pages that refuse plain clients) and take the candidate of kind `video`
  or the `.gif` link. Their search APIs need keys and stay unused.
- A film or series clip the user supplies: `"$MEME" import PATH`.

Prefer a source without burned-in captions or watermarks, under ten seconds, at
least 300 px on the short side. Video sources need ffmpeg (`ffmpeg.kind` in the
context); GIF and WebP sources work everywhere. Downloads share the
`network.max_download_mb` limit.

## Recording provenance

`fetch` stores the image URL, the page (`--page`), the provider (`--provider`),
retrieval date, dimensions and SHA-256. These flow into the sidecar. Licence is
recorded as `unknown` unless a source states one. Meme images are generally
copyrighted material of unclear status; never describe them as public domain or
freely licensed without evidence.

## After a successful new discovery

Add the template so the next request finds it locally:

```yaml
id: blinking-white-guy
name: Blinking White Guy
aliases: [Drew Scanlon Reaction]
composition_type: reaction
description: A man does a slow double-take blink. Quiet disbelief at an earnest absurdity.
use_cases: [incredulous reaction to an absurd statement]
avoid: [anger, enthusiasm]
humour: [disbelief]
tone: [deadpan]
era: "2017"
license: unknown
sources: {image_url: "https://…", page_url: "https://knowyourmeme.com/memes/…", provider: knowyourmeme}
```

`"$MEME" registry add entry.yaml` records it as automatically inferred. Fields
the user corrected earlier stay as they are.
