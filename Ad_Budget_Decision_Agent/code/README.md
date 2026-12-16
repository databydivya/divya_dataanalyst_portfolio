# Campaign allocation agent

The full design is in [DESIGN.md](DESIGN.md).

## My design decisions

Before any code was written, I wrote five design decisions so the
agent wouldn't make up math, leak future data, or blow through
free-tier API limits. I then had Claude Code check them against the
actual data. It found eight places where my plan didn't fit, and I
revised the design before building.

1. Execution order. The written questions and limit notes often change
what counts as a valid outcome, set minimum thresholds like "at least
9 outcomes", or define fixed block prices. Because those rules change
the math, the agent first reads the brief and turns the question and
limit notes into structured rules. Only then does Python keep the
latest report on or before as_of, run the exact math, pass a summary
plus any needed images or video keyframes to the AI for judgment, and
finally rank and split the budget.

2. Rules vs. AI. The LLM never does arithmetic or enforces hard
limits. Python and SQL handle exact dates and cutoffs, eligibility,
spend and unit caps, limits in both directions (<= and >=), and all
conversion math, including test cost, timing, CTA rates and net value
per dollar. Gemini 3.5 Flash-Lite is used only for judgment:
understanding the question, reviewing ad copy, carousel images and
video frames, weighing A/B tests, and writing rationales. After every
AI response, Python checks that each ID, number, date and timestamp
exists in the inputs. If the AI invents something, or proposes a test
comparing two different ads when the client didn't ask for that,
Python replaces it with a safe template. If the AI leaves out a test
the client asked for, Python adds a single-ad template test.

3. Models, quota and fallback. On the free tier, Gemini 3.5 Flash-Lite
allows 15 calls a minute and 500 a day, and Gemini 3.8 Flash only 20
a day. Flash-Lite is the main engine: questions are parsed about 20
at a time, routine text cases are bundled 2-3 per call, and media
cases go 1 per call. The final run used 369 calls. A sliding-window
pacer watches both calls and tokens per minute, every response is
cached on disk with its token counts, and a rule-based fallback
guarantees all 500 rows finish. In the final run, no row needed the
full fallback.

4. Funding gate (definition of done). An ad gets money only if it
passes every check: it is a client ad, never a competitor's; its
scope is eligible; it has its own delivery history in that scope
before as_of; it has more than 0 confirmed outcomes unless it is an
explicit test slot; it passes the secondary limit named in the
request plus any extra check the question explicitly requires, where
pending or zero-denominator metrics count as unknown and unknown
fails; and it stays under dollar and unit caps. Passing ads are
ranked by the client's objective, or booked as all-or-nothing blocks
when the question or limit notes say so, with the block price
subtracted in net value cases. Anything unsupported stays
unallocated.

5. How I measured quality. The rules core was built and checked
against all 37 worked samples, so 37/37 is a regression check, not an
unbiased score. The 10 samples I planned to hold back were seen
during development. For all 500 scored requests, an evaluator
recomputes numbers from the raw SQLite rows to verify budget math,
limits, cutoff dates and citations. It reports 500 pass, 0 warn,
0 fail, but it shares the required-test patterns with the agent, so
it proves the rules and math, not the quality of the writing. For
quality, I used Gemini 3.8 Flash as a second-opinion judge on 10
samples covering every question type. It found gaps the rules
missed, which we fixed: the judge went from 5 pass / 3 warn / 2 fail
to 8 pass / 2 warn / 0 fail. The judge is not perfect either: it
gave case_34 full marks for a generic template test. I also
hand-checked real scored cases myself, including case_36, case_50,
case_153, case_43 and case_74.

### Known gaps

- 21 of the 50 required-test rows use the single-ad template test, because the AI still left the test out.
- The case_08 stress-test rate ("what would one more return mean") is still AI arithmetic. It should
  move to Python; today, a wrong number is caught by the number check and replaced by a template rationale.
- The "at least N confirmed outcomes" rule is built and tested but never triggers in this data
  (see "Built but never triggered" below).

## Technical details

The sections below describe how the code implements the decisions above.

## Setup

Python 3.12. Install `pip install -r code/requirements.txt` (certifi for TLS
verification, opencv-python-headless for video keyframes). Put the Gemini key
in `.env` as `GEMINI_API_KEY=...` or in the environment; it is never printed
or written to any file.

Reproduce `output.csv` (uses `code/cache/` when present):

```bash
python3 code/main.py
```

`python3 code/main.py --no-ai` writes the rules-only fallback for every row.
The run refuses to write `output.csv` unless the schema check passes (exact
header, one row per scored case in input order, compact JSON arrays of
objects, UTF-8, LF). Per-case traces go to `code/traces/scored/`.

Tests:

```bash
python3 -m unittest discover -s code/tests -v
```

`code.zip` holds the contents of this `code/` folder. Unpack it as `code/` next to the supplied
`dataset/` folder, or set `ORCHESTRATE_DATASET_DIR`. The model cache is not shipped, so a fresh
run without it makes about 360 Flash-Lite calls (see `evaluation/usage_report.md`).

## How completed comparisons are used

- Only A/B rows reported by the cutoff whose deliveries are in the case view are used.
- When an arm has several deliveries, the AI decides from the assignment notes which
  deliveries belong in the arm (`agent/arms.py`). It can include or exclude a delivery and must
  give a reason, but it can't move a delivery to another arm. Python checks the answer.
  - Refills from another pool or roster are excluded.
  - A comparison is `valid`, `pending` (a named check is still open) or `invalid` (assignment
    was broken, for example re-paced, opt-in-only or unlinked keys).
- Python pools spend, outcomes and secondary counts over the included deliveries only. An
  element is credited only when the result is valid and the arms differ in that element.
- Ads in a multi-delivery arm the AI has not assigned are never funded (decision F).
- `comparisons_json` reports each analyzed comparison: the per-arm numbers, the assignment
  review and the finding.

## Rate limits

`agent/llm.py` paces calls with a 60-second sliding window: at most 14 calls
and 200K tokens per minute (published limits are 15 RPM and 250K TPM). Each
call's tokens are estimated before it is sent (about 4 characters per token,
plus 270 per image and 2K for output) and corrected to the real count after,
so a burst of video-keyframe calls pauses before it goes over.

## Proposed tests (Python side)

When Python decides a case needs a test, it passes `test_required` (with the reason) to the AI. The
judge-v4 prompt then requires one single-ad test that varies the exact element the client asked
about. On the 50 required-test rows, the AI test passed the checks in 27. In 21 the AI still left it
out, and in 2 its test failed the single-ad check; those 23 use the template.

- **When a test is required** (`agent/testplan.py::test_requirement`): the request asks for a
  test design or an A/B design, or asks whether a priced or signed test slot can be bought or
  deliver a result. A conditional request ("a follow-up test for ad_X only if the current
  cohort has a settled count of zero") counts only when that ad's latest delivery has a
  settled count of 0 at the cutoff. If it is still pending, no test is proposed.
- If the AI leaves out a required test, Python adds the single-ad template. On the
  2026-12-13 cached run this happened in 49 rows. They are listed in `run_summary.json` under
  `ai_retry_cases_required_test`, to rerun through the AI after the quota reset.
- **Base ad** of the template: a client ad the request names; otherwise a funded ad that
  passes the secondary limit in the test-slot scope (case_50: ad_01 in New York); otherwise
  the largest allocation.
- **Cost, capacity and timing** come from the in-effect limit note that signs the slot:
  - cost = per-arm media × 2 + setup, or the option's total;
  - capacity: recipients per arm must not exceed what's available;
  - delivery days = ceil(required per arm / per arm per day);
  - result date = start + delivery days + review days (the start is day zero);
  - `fits_deadline` compares the result date with the date in the request.
  When a note offers Standard and Accelerated slots, the largest feasible option is chosen
  and every option is listed. Any test timing the AI gives is ignored.

## Checks on AI text

The AI writes only text. Python checks it at once, case by case:

- every number in AI text must appear in the inputs; a failing field is
  replaced by the rules-only template;
- every date in AI text must be a date that appears in the inputs;
- a creative rec is dropped if it makes a visual claim (frame, shot, image, crop and so
  on) about an ad with no image or frames sent, or cites a timestamp outside that ad's
  video segments and sent frames;
- every proposed test must use one base ad, unless the request itself names
  two or more ads or asks for a test between ads. A test that compares two
  ads anyway (case_636: ad_139 vs ad_187) is replaced by the single-ad
  template, which varies one element of the base ad and holds the rest fixed.

## Baseline and test-set honesty

- **Baseline (2026-12-12):** the rules-only core (`agent/plan.py`, no AI
  input) reproduces all 37 worked sample allocations and unallocated
  amounts exactly (`tests/test_allocate.py::SampleRegression`).
- **The 10 held-out samples are not unseen.** The rules-only core was
  built after studying the worked sample plans (allocation pattern, cap
  filling, net value formula) and was checked against all 37, including
  the 10 meant for holding out, before any holdout split was made. Its 37/37 result is therefore a
  regression check, not an unbiased test score. The holdout stays useful
  only for parts built after this point (rule parser, creative judgment,
  comparisons, rationale), and even then the core underneath them was
  built with all 37 in view.

## How the allocation mode is chosen

The AI rule parser chooses between `fill_to_caps` and `block` mode. It must
quote the exact phrase that triggers block mode, and Python checks that the
quote is really in the case text. A verbatim-rule safety net backs this up:
if a known block phrase ("Signed indivisible booking", "Signed account
finance terms for this full $N booking") appears verbatim in a limit note in
effect at `as_of` and the AI still chose fill mode, the rule overrides to
block mode with the rules-only block offers. Such rows are marked
`mode_overridden_by_rule`, and the evaluation reports their count. On the
first run this happened in 4 scored cases (case_346, case_470, case_518,
case_626). Phrases that appear only in the question (e.g. "one more $N
block") do not trigger the override; there the AI's choice stands.

## Assumptions not yet tested

- **Eligible scope with no scope cap** (`case_scopes.max_spend_usd` is NULL
  and `eligible = 1`, 80 scopes in 73 cases). These are treated as having no
  scope-level cap. Any in-force `ad_limits` cap still applies, and the request
  budget always does. None of the 37 worked samples contains such a scope, so
  this is unverified.

- **net_value always subtracts the price** (decided 2026-12-12). Net
  value = gross contribution − price paid. For observed history the price
  is the observed spend. For a block it is the block price:
  `projected = floor(outcomes / spend * block_price)`,
  `gross = projected * (contribution per unit − incentive per unit)`,
  `net = gross − block_price`. A block with net value ≤ 0 is never funded.
  `decision_metrics_json` and the rationale report both gross and net. The
  6 requests that don't say whether to subtract (listed below) follow the
  same rule as the other 46, which is unverified for them.

## Built but never triggered: "at least N confirmed outcomes"

The parser reads "Require at least N confirmed outcomes before funding an unproven option",
and the funding gate applies it (unit-tested in `tests/test_allocate.py`). In all 40 scored
cases with this rule, the weakest ad with confirmed outcomes has exactly N+2. So the rule never
excludes an ad in this data: it is built and tested, but never triggered.

## Background: net_value wording in the data

The 37 samples and the 52 scored net_value requests show three wordings:
  1. 36 scored requests plus both net_value samples (case_12, case_27) give
     `outcome_value_usd` and ask for observed net contribution. The samples
     compute it as `outcomes * value - observed spend` (case_12, ad_51:
     19 * 26 - 58 = 436). Spend is subtracted.
  2. 10 requests call the reservations "full-budget alternatives" and say
     explicitly to "subtract the reservation price from total contribution",
     after subtracting the per-order incentive. The price is subtracted.
  3. 6 requests ("one more $125 block ... signed contribution ... already
     reflect returns") don't say either way, and no sample covers them. All
     their products share one block price, so subtracting it doesn't change
     which product leads. It only changes the reported value and whether the
     value is positive.

## Evaluation and usage

```bash
python3 code/evaluation/main.py      # writes code/evaluation/evaluation.md, no model calls
python3 code/tools/usage_report.py   # writes code/evaluation/usage_report.md from calls.jsonl
python3 code/tools/judge_holdout.py  # dry run of the gemini-3.8-flash judge plan (no calls)
```

The evaluator does not use the answers. It rebuilds the evidence from the raw SQLite rows
with its own as_of filter and checks each scored row:

- **Evidence:** cited IDs exist, nothing is reported after as_of, scopes belong to the case,
  and the brief is cited.
- **Reasoning:** spend, outcomes, secondary rates, primary values and block projections are
  recomputed from the raw reports. Creative recs must name client ads, and timestamps must match
  a keyframe, segment boundary or question time. Each test must use one base ad and have
  correct cost, budget-fit and deadline fields. Arm results credit an element only when valid.
- **Decision:** checks the budget sum, eligibility, client ads, scope caps, ad limits in
  effect, the secondary limit, confirmed outcomes, "at least N", extra checks, block price and
  block net > 0, and the ranking against unfunded rows that pass and still have room.

Each case gets pass / warn / fail. The summary reports AI vs template paths, block-mode rule
overrides, single-ad template replacements and the 37-sample regression.

**What the evaluator can and cannot catch.** It checks rules and math: data after the cutoff,
IDs, caps, limits, budget sums, recomputed metrics and test cost and timing. It cannot
judge whether a text answer is good. It also uses the same required-test patterns as the agent
(written separately but kept in step), so a request phrasing that both miss goes unnoticed. This is
why the final run shows 500 pass: the agent's own checks already replace or block anything the
evaluator would flag. Quality gaps are caught by the held-out judge (`gemini-3.8-flash` on
10 samples), not by the evaluator. Two examples:

- case_32: the follow-up test varied the flavor, not the cup-count framing the client asked about.
- case_34: no test, the wrong video segment, and CTA rates not computed.

Both were also the reason for two changes. Video CTA clicks per 100 playbacks, segment retention, the
opening segment and the highest-CTA segment are now computed in Python (`agent/videometrics.py`), passed to
the AI and written into `evidence_refs_json`. For net_value cases, net value per dollar of spend
is in `decision_metrics_json`, for example case_12: ad_53 $5.39 in the Midwest vs $4.70 in the Northeast.

**Cache and prompt versions.** The judgment cache key holds the v3 prompt and the payload, minus
fields derived only from other payload fields (CTA rates, net value per dollar). Rules added to the prompt
after v3 go out with every new call, and each answer records its `prompt_version`. So the cached
v3 answers stay valid, and only cases listed for refresh are asked again.
