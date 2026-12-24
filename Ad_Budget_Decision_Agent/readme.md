# Ad Budget Analysis: Which Ads Should Get the Money?

SQL · Python · A/B test analysis · KPI metrics · data validation

🏆 **Ranked #180 of 4,448 participants (top 4%), score 75.8 / 100** · HackerRank Orchestrate, December 2026 (24-hour hackathon)

A marketing agency has 30 client campaigns and 500 budget requests. For each request, I looked at which ads should get the next dollar, where they should run and how much to spend, while staying inside the limit the client cares about.

## Results

- 361 of the 500 plans spent the full budget, 130 spent part of it and 9 funded nothing.
- Every budget reconciled. Allocated plus unallocated money equals the budget in all 500 plans.
- All 37 worked samples were reproduced. I had seen them while working, so this only shows that later changes didn't break anything.
- 4 A/B comparisons were marked invalid, so they didn't influence any budget decision.

![Where the 500 plans landed](images/04_budget_outcomes.png)

## The business question

The obvious answer is often wrong:

- One ad gets the most clicks, but another brings in more real orders.
- The cheapest ad per order can break the client's limit, such as a return or uninstall rate.
- Some results are still pending on the decision date.

Each plan had to back up its numbers with evidence and leave money unspent when the evidence didn't support spending it.

## The data

8 SQL tables, 30 campaign briefs and 88 media files (60 images, 28 videos).

| Table | What it holds |
|---|---|
| `ads` | Ad copy, call-to-action, media, client vs. competitor |
| `case_scopes` | Markets, audiences, placements, eligibility, spend caps |
| `ad_limits` | Ad-level caps, with a free-text notes column |
| `delivery_report` | Impressions, clicks, spend per delivery |
| `outcome_reports` | Funnel and outcome counts, by reporting date |
| `secondary_reports` | Guardrail metrics as numerator / denominator |
| `ab_tests` | Completed A/B comparisons and their test groups |
| `video_segment_metrics` | Viewers and CTA clicks per video segment |

![The data: 8 tables and how they connect](images/05_data_map.png)

## How I analyzed it

### Used only what was known on the decision date

Reports were restated over time, and one count dropped from 273 to 143 after review. I kept the latest report on or before each cutoff date, so no plan used future data. 54 outcome reports and 71 secondary reports were dated after their cutoff and had to be ignored.

### Compared the right audience

In one sample, a city's best numbers came from an audience that couldn't be booked. Filtering to the exact group that could be booked changed the answer.

### Treated client limits as hard limits

If a rate was still pending or had nothing to divide by, the ad was not funded. In one case, a video cost only $6 per order but had 12% uninstalls against a 10% limit, so the plan funded the $9 text ad.

### Defined each metric first

- Cost per outcome = spend ÷ confirmed outcomes. With zero outcomes, it is marked unavailable.
- Rates come from the raw numerator and denominator.
- Net value = projected units × contribution per unit − the price of the booking, with projections rounded down.

### Checked the A/B tests before trusting them

In 4 comparisons, a test group included extra deliveries from a different audience, so I marked them invalid. A change to an ad only got credit when the test isolated that change.

## A result I checked by hand

In one $125 booking, the product earning less per unit won. I went back to the raw records to see why.

| | Product A | Product B |
|---|---|---|
| Past units / spend | 280 / $1,340.64 | 224 / $1,340.64 |
| Projected units for a $125 booking | 26 | 20 |
| Contribution per unit | $22 | $25 |
| Net after the $125 booking | **$447** | $375 |

Product A sold more units for the same spend, so its net value was higher.

![Hand-check: the product earning less per unit won](images/03_case36_handcheck.png)

## An error I found afterwards

After submitting, I reviewed the plans that funded nothing. In 7 of them, a limit of "at least 82%" had been applied to the wrong metric, a failure rate. That blocked every ad and left about $920 unspent. My check had confirmed that the number appeared in the request, but not that the request named that metric. Next time I would check that the number and the metric belong together.

I would also label about 50 requests by hand first, so the results can be measured against answers I trust.

## My role

I designed the approach, chose the rules and metrics, and checked results against the raw records. The code was built with Claude Code, an AI coding assistant. SQL and Python handled every number, and an AI model helped read the written requests and review the ads.

The code and technical notes are in the [code folder](./code).

---

*The dataset is synthetic and belongs to HackerRank, so it isn't included here.*
