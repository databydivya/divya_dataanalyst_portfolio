# Campaign allocation agent: design (v2)

v1 was the participant's original design. v2 adds the participant's decisions
A to H from 2026-12-12. Any change to this design is asked about first.

## 1. Flow (per request, strict order)

1. Load the request row and the campaign brief (`campaign_id` -> brief file).
2. Build the case's **as_of view** in Python (section 3). Nothing dated after
   `as_of` reaches the next steps.
3. **Rule parse (Flash Lite).** Input: question text plus the case's visible
   `ad_limits.reason` notes. Output in a fixed JSON format: extra rules only,
   such as closed markets, "at least N confirmed outcomes", test slot prices,
   fees, deadlines, block quotes, signed contributions, rounding and the
   allocation mode. Each limit is labelled in_force, superseded or
   not_approved. **[A, C]**
   - Objective, success_event, secondary metric, operator and limit come
     from `marketing_requests.csv`, not from the AI. **[C]**
   - Number check: every number the AI extracts must appear in the question,
     the brief or a limit note. **[A]**
4. Eligibility filter (Python): client ads only, eligible scopes only, using
   only limits that are in effect and in force.
5. Exact math (Python): cost per outcome, rates, counts, net value and
   projections.
6. **Case judgment (Flash Lite):** creatives, images and video stills are
   inspected only where they could change the decision. A/B arm membership
   comes from the `assignment_method` notes, and Python sums only the
   deliveries the AI assigns to each arm. **[F]**
7. Allocate. The mode comes from the question or the limit notes **[B]**.
   The parser must quote the exact block trigger. Python checks the quote
   is in the case text and is a known block phrase, then forces block mode
   when a valid trigger is quoted, and refuses block mode without one:
   - `fill_to_caps`: rank passing ads by objective and fill each up to its
     caps, then the next one.
   - `block`: all-or-nothing blocks at the signed price, at most one when the
     blocks are alternatives. Otherwise nothing is booked.
8. Output schema check, then write the row. Every row records whether the AI
   path or the rule-based fallback produced it.

## 2. Funding rule (all must hold)

- It is a client ad. Peer ads are benchmarks only.
- The scope is eligible.
- The ad has delivery history in **that exact scope** on or before `as_of`,
  with **more than 0 confirmed outcomes**, unless it is an explicit test
  slot. **[H]**
- The primary outcome has settled by `as_of`.
- The secondary metric named in the request, matched by name, passes its
  limit (`<=` or `>=`). Other secondary metrics on the delivery are ignored
  **[E]**, unless the question explicitly requires a check on one of them
  (e.g. "zero live-mode misroutes" in case_382/case_429). Such a check is
  enforced as a question rule on the same deliveries (decided 2026-12-12).
  Pending, missing or zero-denominator counts as unknown, and unknown fails.
- If an ad has several deliveries in one scope and any is an A/B arm
  delivery, only an AI arm assignment makes it fundable. Without one,
  including on the rules-only fallback path, the money stays unallocated
  with the reason recorded (decided 2026-12-12).
- The ad is under its spend cap and unit cap (`remaining_capacity`).
- It passes every rule extracted from the question.

Caps: scope `max_spend_usd` applies when present. An eligible scope with no
scope cap has no scope-level cap. Any in-force `ad_limits` cap still
applies, and the request budget always does. **[D]** This is an untested
assumption, noted in the README.

## 3. as_of view (Python, `agent/asof.py`)

| Source | Rule |
| --- | --- |
| deliveries | `delivery_date <= as_of` |
| outcome_reports | Per (delivery, event): the latest row with `reported_on <= as_of`. If that row has `count` null, the outcome is pending, even when `settles_on <= as_of`. |
| secondary_reports | Same as outcome_reports, per (delivery, metric). Only the request's metric is kept. **[E]** |
| ad_limits | Visible if `reported_on <= as_of`. In effect if `effective_on <= as_of`. Limits that are visible but not yet in effect are kept as notes only. |
| ab_tests | Rows with `reported_on <= as_of` whose deliveries are in the case's view |
| video_segment_metrics | `reported_on <= as_of`, for deliveries in view |
| peer evidence | Peer ads of the same campaign. Their deliveries and reports use the same cutoff rules. |

The view also counts the rows it hid after the cutoff, so traces can show
them.

## 4. net_value (decided 2026-12-12)

The price paid is always subtracted, in all 52 net_value requests:
- Observed history: `gross = outcomes * value`, `net = gross - spend`.
- Block: `projected = floor(outcomes / spend * block_price)` (exact
  fractions), `gross = projected * (contribution - incentive)`,
  `net = gross - block_price`.

A block with net <= 0 is never funded. Output and rationale report both
gross and net.

## 5. Models, quota, cache, fallback

- Gemini 3.5 Flash Lite (`gemini-3.5-flash-lite`, 15 RPM / 500 RPD) is the
  only model used during development and the scored run. Rule parsing runs
  about 20 questions per call. Routine text-only cases run 2-3 per call, and
  media or video cases 1 per call. Target: 250-300 calls per full run.
- Gemini 3.8 Flash (`gemini-3.8-flash`, 5 RPM / 20 RPD) is **off** until one
  final evaluation run. It acts as a second-opinion judge on the 10 held-out
  samples only.
- TLS uses the `certifi` CA bundle, with verification on.
- Disk cache per case_id. Each cache file stores the response and its token
  counts, so the usage report covers runs that span a quota reset.
- Calls are paced at 60/RPM seconds, with exponential backoff on per-minute
  429s. On a daily-quota error the run stops, saves the cache and resumes
  after the reset.
- If the key is missing or a call fails, the rule-based fallback fills the
  row.
- The key lives only in `.env`. It is never printed, logged or written to
  submitted files.

## 6. Media

- `ads.media_path` can hold several paths separated by newlines (carousel).
  They are split on newlines.
- Video keyframes are taken at the opening, the end and any timestamp the
  question or `video_segment_metrics` flags. The model gets the stills plus
  the segment numbers. Frames come from `opencv-python-headless` (requirements.txt), not a system ffmpeg.

## 7. Measurement

- 10 of the 37 samples are held out and stratified so every question type
  is covered. Tuning uses the other 27. **[G]**
- Unit tests cover blocks, test slots and "at least N" rules. **[G]**
- The participant hand-checks 2 real scored cases per question type.
- Scores: ad picks, closeness of the dollar split, edits and tests, and rule
  violations. AI and fallback paths are reported separately.
- Answer-free checks on all 500 cases: the budget adds up, no cap or limit
  is broken, no data after `as_of` is used, and every cited ID exists. One
  verdict per case goes in `evaluation/evaluation.md`.
