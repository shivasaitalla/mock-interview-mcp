# System Design Interview Rubric

Seven dimensions, four levels. Scored independently — **there is no composite score**
(see `judge-rules.md` for why).

This rubric is original text. It is informed by the convergent structure of six public
interview frameworks, not copied from any of them. See `../NOTICE.md`.

## The convergent core

Every public framework surveyed agrees on four phases:

1. Clarify requirements and scope
2. High-level design
3. Deep dive on selected components
4. Trade-off reasoning throughout

Capacity estimation appears in five of six but at wildly different positions, and one
source argues for skipping it. We therefore score estimation on **whether it changed a
decision**, not on whether it happened.

## Dimensions

| # | Dimension | What it measures |
|---|---|---|
| D1 | Scope Discipline | Establishes what is being built and what is not, *before* designing. Turns a vague ask into a prioritised feature list plus quantified quality targets. Asks rather than assumes. |
| D2 | Prioritisation | Chooses which parts of an under-specified problem matter, and spends time in proportion. Neither ratholes early nor spreads thin. |
| D3 | Design Coherence | Produces a system where a request can be traced end to end. Components connect; nothing is a box with no inputs. |
| D4 | Depth Under Probe | When pushed, goes down a level — mechanism, not vocabulary. Survives two follow-ups on the same point. |
| D5 | Trade-off Reasoning | For each significant choice, names a rejected alternative and the cost of the chosen one. Never presents a decision as free. |
| D6 | Operational Realism | Volunteers failure modes, bottlenecks, and what breaks at the next order of magnitude. |
| D7 | Collaboration Under Pushback | Explains clearly, checks in before deep dives, and when challenged either updates or defends with a reason — not with repetition. |

## Levels

`L1 Developing` · `L2 Mid` · `L3 Senior` · `L4 Staff+`

| | L1 Developing | L2 Mid | L3 Senior | L4 Staff+ |
|---|---|---|---|---|
| **D1 Scope** | Designs before scoping. Assumes requirements. | Asks a few clarifying questions, mostly functional. Accepts given numbers without testing them. | Separates functional from quality requirements and quantifies the latter. Explicitly scopes things out. | Challenges the premise where warranted. Names which requirement is the binding constraint and designs from it. |
| **D2 Prioritisation** | Interviewer steers throughout. | Covers the obvious path; needs prompting to pick what matters. | Drives. States what they will cover and what they will defer, and why. | Front-loads the property that dominates the design and lets it shape every later choice. |
| **D3 Coherence** | Components named but not connected. No traceable request path. | A working flow exists for the main use cases. | Working flow plus clean separation of concerns. | Design holds up when a second use case or a region is added. |
| **D4 Depth** | One level deep. Restates vocabulary when pushed. | One approach per problem, explained correctly. | Two approaches compared per key problem, unprompted, at mechanism level. | Goes below the obvious answer — coordination, failover, reconciliation — and knows where their own design gets ugly. |
| **D5 Trade-offs** | Presents choices as free. | Names trade-offs when prompted. | Names the cost of the chosen option unprompted, not just the benefit. | Identifies trade-offs the field does not resolve, picks one, and says what would make them flip. |
| **D6 Operational** | Not raised. | Mentions monitoring or scaling if asked. | Names bottlenecks and the next scaling step. | Volunteers failure modes, recovery, cleanup and abuse surface before being asked. |
| **D7 Collaboration** | Narrates in silence, or talks over probes. | Explains clearly, answers questions. | Checks in before deep dives. Incorporates feedback visibly. | Treats pushback as information. Changes position with a reason, or holds it with one. |

## The calibration rule

The reliable level signal is **not what was said but whether it was volunteered**.

Across every source that distinguishes levels, the same item appears at mid level
"with prompting" and at staff level "unprompted". Therefore `volunteered` is a
first-class field on every answer-key item, not a footnote.

## Weighting

Ship unweighted. Only two sources state any ordering and both are single-vendor
claims, not consensus. Weights are a config knob, defaulted off.

## The diagram

D3 alone is shown the candidate's board, frozen when the interview ended and written as
Mermaid: the labelled components and the arrows bound between them. Layout, colour and
loose text are not part of it, and nothing drawn after the end is.

- The diagram items are graded from the diagram: an item is addressed only when a line of
  the diagram shows it. Transcript items may cite the diagram as well as the candidate's
  words.
- No diagram, or connectivity left unfinished (a component with no arrow, or a path that
  stops short of where the item needs it to go), is not evidence. Mark the item
  not_addressed: an unfinished board is an abstention, never a low score.
- Where the diagram and the transcript disagree, mark neither down. Grade each item on the
  evidence that supports it, and ask the candidate which they meant as a diagram question.
