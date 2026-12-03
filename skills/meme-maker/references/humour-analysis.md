# Humour analysis

Do this before searching. The goal is a template whose conventional meaning
matches the structure of the joke. A matching facial expression alone is weak
evidence.

## 1. State the joke in one neutral sentence

"A thing meant to be temporary became permanent and load-bearing." Strip the
specifics (product, team, tool); they belong in the caption.

## 2. Identify the structure

| Structure | Shape of the joke | Template families that carry it |
|---|---|---|
| Irony, sarcasm | The stated attitude is the opposite of the real one | deadpan reaction images, mock-praise |
| Hypocrisy, contradiction | One party holds two incompatible positions | Two Buttons, same-picture comparisons |
| Frustration | A task resists reasonable effort | One Does Not Simply, exasperated reactions |
| Resignation | Calm acceptance of ongoing failure | This Is Fine, Hide the Pain Harold |
| Existential humour | Smallness against an indifferent system | staring-into-distance stills |
| Absurdity | Logic followed to a ridiculous end | Expanding Brain, surreal formats |
| Disbelief | An earnest statement is absurd on its face | Blinking White Guy, side-eye reactions |
| Schadenfreude | Pleasure at trouble, often self-caused | Disaster Girl |
| Self-deprecation | The speaker is the fool | Clown Applying Makeup |
| Overconfidence | Certainty ahead of evidence | Roll Safe, Change My Mind |
| Unintended consequences | A plan defeats itself | Gru's Plan, Surprised Pikachu |
| Escalation | Each step goes further than the last | Expanding Brain, Clown Applying Makeup |
| Preference, comparison | A chosen over B | Drake, Tuxedo Pooh, Distracted Boyfriend |
| Anticipation versus reality | The expected outcome fails to arrive | Panik Kalm Panik, Anakin and Padme |
| Bureaucratic absurdity | Process defeats purpose | demotivational posters, deadpan reactions |
| Collective recognition | "Everyone here has lived this" | plain reaction image with a caption |

These pairings are starting points for search terms. Decide per request.

### Several variants: one structure each

Most jokes fit more than one structure. "The meeting about reducing meetings"
reads as bureaucratic absurdity, as disbelief and as unintended consequences.
When a request gets several variants, list the structures the joke supports and
give each variant a different one, so the set differs in how the joke is told
as well as in the picture. Two variants share a structure only when the joke
supports fewer structures than there are variants; say so in the reply.

### The wildcard

When `preferences.wildcard` is true and the request gets three or more variants,
one variant is a wildcard: a template absent from `recent_templates` that a
first search would miss, such as an obscure or newly circulating template, an
unusual still, or a format from outside the usual families (a stock photo, a
painting, a diagram, a screenshot format). It must still carry the joke; skip
it and say so when nothing unexpected fits. It may fill the
`discovery.fresh_variants` slot. Label it "(wildcard)" in the gallery and in
the reply.

## 3. Count the roles and beats

- One observation, one reaction: reaction image with a caption.
- Two options, one preferred: comparison.
- Three parties (tempted, temptation, neglected): object labelling.
- A sequence with a turn: comic or multi-panel.
- Three or more rising steps: escalation.

A template with the wrong number of slots forces filler text. Reject it.

## 4. Settle tone, audience and subtlety

- Tone: deadpan, gleeful, weary, smug, absurd. Follow an explicit request or a
  stored `preferences.tone`.
- Audience: a general template for a mixed audience; niche or obscure templates
  only when the user asks or the audience clearly shares the reference.
- Subtlety: a subtle request favours a bare reaction image and a short caption.
  A broad request tolerates a loud, familiar macro.

## 5. Check the conventional meaning

Before settling, confirm how the template is normally used (registry
`description`, `use_cases`, `avoid`, or the Know Your Meme entry). Common traps:

- **Drake** needs two alternatives. A single complaint has nothing for the second row.
- **Distracted Boyfriend** needs someone wronged by the distraction. A plain
  upgrade from old to new lacks the betrayal.
- **This Is Fine** is about denial of a known, ongoing disaster. A sudden
  surprise calls for Surprised Pikachu or a disbelief reaction.
- **Surprised Pikachu** needs a predictable consequence. A real surprise misuses it.
- **Expanding Brain** is ironic. A sincere bad-to-good ranking reads as its opposite.
- **Tuxedo Pooh** restates one thing in fancier words. Two different things belong on Drake.
- **Success Kid** celebrates a small win. Using it for sarcasm confuses readers.

## 6. Write the caption (only when the user gave a situation)

- One idea. Aim for under fifteen words.
- Prefer the concrete noun: "the workaround" beats "technical debt in general".
- State the situation and let the image react. Explaining the joke kills it.
- Match the template's grammar: "One does not simply …", "Is this …?".
- No emojis, hashtags or exclamation marks unless the user wants them.
- Sentence case for reaction captions and panels. Upper case belongs to classic macros.

## 7. Form search terms

Combine the structure, the reaction and template vocabulary:
`"reaction image" deadpan disbelief meeting`, `meme "plan backfires" template`,
`<meme name> blank template`. Leave the user's private wording out.
