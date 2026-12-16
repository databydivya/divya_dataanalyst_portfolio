# Are the Campaigns Working? — Ad Budget Decision Agent

**HackerRank Orchestrate · December 2026 · 24-hour hackathon**
*Data analysis · SQL · Python · A/B test analysis · data validation · LLM-assisted judgment*

🏆 **Ranked #180 of 4,448 participants (top 4%) · Final score 75.8 / 100**

> A marketing agency has 30 client campaigns and 500 budget requests. For each one: which ads should get the next dollar, where should they run, and how much — without breaking the limit the client cares about?

---

## The business problem

On budget review day, the "obvious" answer is often the wrong one:

- One ad gets the **most clicks**, but another brings in more **real orders**.
- The **cheapest** ad per order can break a limit the client set — like a return rate or an uninstall rate.
- Some results are **still pending** on the decision date and can't be trusted yet.

For each of 500 requests, the plan had to fund the right ads, respect budgets, spend caps and the client's secondary limit, cite the evidence behind every number — and **leave money unspent when the evidence didn't support spending it**.

![Where the 500 plans landed](images/04_budget_outcomes.png)

## My role

I designed the approach and owned the decisions; I built it with **Claude Code** as the coding assistant and used Claude chat to review my design. My work was:

- Writing the five design decisions before any code (data flow, rules vs. AI, quota and fallback, definition of "done", how to measure).
- Checking those decisions against the real data, and revising them when they didn't fit.
- Making the judgment calls along the way (e.g. how to value block bookings, what an uncapped scope means).
- Verifying results by hand against the raw records instead of trusting summary scores.

## The data

8 SQLite tables + 30 campaign briefs + 88 media files (60 images, 28 videos):

| Table | What it holds |
|---|---|
| `ads` | Ad copy, call-to-action, media, client vs. competitor |
| `case_scopes` | Markets, audiences, placements, eligibility, spend caps |
| `ad_limits` | Ad-level caps, with a free-text notes column |
| `delivery_report` | Impressions, clicks, spend per delivery |
| `outcome_reports` | Funnel and outcome counts, by reporting date |
| `secondary_reports` | Guardrail metrics as numerator / denominator |
| `ab_tests` | Completed A/B comparisons and their arms |
| `video_segment_metrics` | Viewers and CTA clicks per video segment |

![The data: 8 SQLite tables and how they connect](images/05_data_map.png)

## Data analysis decisions that mattered

**1. Point-in-time correctness (no future leakage).**
Each request has an `as_of` cutoff. Reports are restated over time (one count went from 273 to 143 after review), so for every delivery I kept only the **latest report on or before the cutoff**. 54 outcome reports and 71 secondary reports were dated after their cutoff and had to be ignored; 184 limits took effect after their case's cutoff.

**2. Eligibility by scope, not by city name.**
In one sample, a city's best-looking numbers came from an audience that couldn't be booked. Filtering by the exact eligible scope — not the city — changed the answer.

**3. Guardrail metrics treated as hard limits.**
The secondary metric is a limit, not a goal. If it was pending or had a zero denominator, it counted as **unknown, and unknown = not funded**. Example: a video ad was cheapest at $6 per order but had 12% uninstalls against a 10% limit, so the plan funded the $9 text ad instead.

**4. Clear metric definitions.**
- Cost per outcome = spend ÷ confirmed qualifying outcomes (zero outcomes → unavailable, not infinite).
- Rates computed from raw numerator / denominator, in the limit's direction (≤ or ≥).
- Net value = projected outcomes × contribution per unit − block price, with projections rounded down.

**5. A/B test analysis with care.**
Some test arms spanned several deliveries, including refills from a different pool. Four comparisons were marked **invalid** because the arms were contaminated — and no creative element was given credit unless the test actually isolated it.

**6. Leaving budget unallocated is a valid answer.**
Spend caps, all-or-nothing block bookings and failed limits often meant the right plan didn't spend everything.

## Approach: exact rules + AI judgment

![How each request becomes a plan](images/01_pipeline.png)

| Python / SQL (exact) | Gemini 3.5 Flash-Lite (judgment) |
|---|---|
| Cutoff dates, eligibility, caps, limits | Reading what each written question really asks |
| All math: rates, costs, net value, test cost & timing | Reviewing ad copy, images, video keyframes |
| Ranking and splitting the budget | Weighing A/B results, proposing edits and tests |
| Checking every number, ID and date the AI writes | Writing the rationale |

The AI never does arithmetic. If its text contained a number that wasn't in the inputs, Python replaced that field with a safe template (6 of 500 rationales).

## Validation & quality checks

- **Regression check:** the rules core reproduced all **37/37** worked sample plans (I saw these samples while building, so this is a regression check, not an unbiased score).
- **Reconciliation:** in all 500 rows, allocations + unallocated = budget.
- **Independent recomputation:** an evaluator rebuilt every number from the raw SQLite rows. I tested the evaluator itself by feeding it a deliberately broken copy, to make sure a "500 pass" wasn't a weak checker.
- **Second-opinion judge:** a stronger model graded 10 samples — improved from 5 pass / 3 warn / 2 fail to **8 / 2 / 0** after fixes.

![Judge results before and after fixes](images/02_judge_before_after.png)

- **Hand-checks against raw records**, for example a block-booking case where the product with *lower* contribution per unit won, because it converted more units per dollar:

| | Product A | Product B |
|---|---|---|
| Historical units / spend | 280 / $1,340.64 | 224 / $1,340.64 |
| Projected units for a $125 block | 26 | 20 |
| Contribution per unit | $22 | $25 |
| Net after $125 block | **$447** | $375 |

![Hand-check: the product earning less per unit won](images/03_case36_handcheck.png)

## Results

- 500 complete campaign plans, schema-valid, every budget reconciled.
- 369 model calls, ~2.6M tokens, about **$1.44** at paid prices (run on the free tier, $0 actual).
- Stayed within strict free-tier limits using batching, a disk cache and a pacer that watched both calls and tokens per minute.

## What I'd do differently (honest lessons)

- **A bug I found after submitting:** in 7 cases, the AI turned "the audited rate must be at least 82%" into an extra check on a *different* metric (a failure rate). Python accepted it because the metric existed and 82 appeared in the question — but it never checked that the question actually mentioned that metric. Every ad was blocked and about $920 stayed unspent. **Lesson: validating each piece separately isn't enough; you also have to check the pieces belong together.**
- My evaluator shared some text-matching logic with the agent, so it couldn't catch shared blind spots. Next time: hand-label ~50 questions and measure both against those labels.
- The worked samples didn't cover the hardest question types (block bookings, test slots, minimum-outcome rules), so hand-checking real scored cases was essential.

## Skills shown

SQL · Python · data profiling · point-in-time / as-of analysis · KPI and guardrail metric design · A/B test analysis · data validation and reconciliation · working with messy free-text fields · LLM-assisted analysis with verification · cost and quota tracking

---

*The dataset is synthetic and belongs to HackerRank; it is not included in this repository. Built during HackerRank Orchestrate (December 2026).*
