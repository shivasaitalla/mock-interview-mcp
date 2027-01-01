# Judge Design Rules

The rubric is the product. These rules exist because LLM judges have a documented
failure mode that would destroy it: **grading adherence to a canonical answer rather
than the validity of a different-but-correct approach.**

This is not speculation. `WebDevJudge` (arXiv:2510.18560) finds judges fail to
recognise functional equivalence between differently-implemented valid solutions.
"Reference answer score bias" is named and measured in arXiv:2506.22316. The
`Curse of Knowledge` result (arXiv:2509.03419) shows the bias *grows with task
complexity* — and system design is high complexity, the worst regime.

The honest counterweight: references usually help *on average*. They buy accuracy on
convergent items and cost it on divergent ones. Hence rule 1.

## Rule 1 — Tag every answer-key item convergent or divergent

- **convergent** — one right answer. `62^7 ~= 3.52 trillion`. Truncating to 7 base62
  chars leaves ~42 bits. A 301 lets the browser cache and therefore bypass the service.
  *Grade these against the key.*
- **divergent** — several valid answers. Database choice. ID generation scheme.
  301 vs 302. Cache topology. *The key is a list of acceptable families. Score the
  reasoning, never the selection.*

## Rule 2 — Make the judge name an acceptable alternative first

Before scoring any divergent item, the judge must state at least one alternative it
would score equally. If the candidate's answer is in no listed family, the judge must
say why it fails **on its own terms** — not that it differs from the key.

> No published study tests this as a prompt intervention. It is a natural composition
> of reference-guided grading and response-set elicitation. Build it, then A/B it.
> This is a candidate for an actual contribution, so measure it rather than assert it.

## Rule 3 — Score `volunteered` separately from `correct`

Two fields per item: was it addressed, and was it volunteered or extracted by probing.
Most of the level signal lives in the second field.

## Rule 4 — Allow "not addressed"

A 35-minute transcript will be silent on many items. Forcing a score into silence is
where leniency bias lives. Give the judge an explicit abstain verdict and count it.

## Architecture rules

- **One judge call per dimension.** Seven isolated calls, not one holistic verdict.
  Binary per-criterion scoring ranks more consistently than holistic scoring.
- **Extract evidence, then score the evidence.** Structurally separate the two steps;
  this beats plain chain-of-thought, which can make the judge reproduce the
  candidate's own mistake.
- **Judge must not be the interviewer.** Same model in both roles gives self-preference
  bias by construction. Different model, or at minimum a separate session with no
  interviewer context.
- **Normalise for length.** Voice transcripts reward the talkative. Verbosity bias is
  well documented; a chatty candidate must not out-score a concise one.
- **No composite number.** Seven dimension scores and a level estimate. A single score
  invites exactly the false precision the category is mocked for.

## Validating the judge

Label a sample blind to the judge's verdicts. Report chance-corrected agreement
(Cohen's kappa). The target is not "high agreement" — it is *the judge agrees with
experts about as often as experts agree with each other*.

When building the human gold set, use **mark-all-acceptable**, not forced choice.
Forced-choice validation has been shown to select judges up to 31% worse than the
multi-label alternative (arXiv:2503.05965) — because on items with several valid
readings, agreement metrics reward judges that mimic arbitrary human choices.

If your conclusions change when you change the grader, you measured the grader.
