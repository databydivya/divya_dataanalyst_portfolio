# Held-out sample review (gemini-3.8-flash judge)

Second opinion on 10 held-out samples. These samples were seen during development, so this is a check on text quality, not an unbiased score.

| Case | Type | Alloc match | Evidence | Reasoning | Decision | Creative | Tests | Rationale | Overall |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |
| case_01 | completed A/B + proposed test with timestamp + creative | True | pass | pass | pass | 2 | 2 | 2 | pass |
| case_32 | completed A/B with element-credit claim + follow-up test | True | pass | pass | pass | 1 | 2 | 2 | pass |
| case_34 | creative edit with video timestamp + proposed test | True | pass | pass | pass | 2 | 2 | 2 | pass |
| case_33 | peer benchmark + creative edit + proposed test | True | pass | pass | pass | 1 | 2 | 2 | pass |
| case_636 | test slot: per-arm cost, room above the minimum | True | pass | warn | pass | 1 | 1 | 1 | warn |
| case_03 | max_confirmed_outcomes objective + forecast | True | pass | warn | pass | 2 | 2 | 2 | pass |
| case_12 | net_value objective (gross minus spend) | True | pass | pass | pass | 2 | 2 | 2 | pass |
| case_22 | peer benchmark with a comparison | True | pass | pass | pass | 2 | 2 | 2 | pass |
| case_08 | cost_per_outcome with forecast | True | pass | warn | pass | 2 | 2 | 1 | warn |
| case_15 | cost_per_outcome with a comparison question | True | pass | pass | pass | 2 | 2 | 1 | pass |

## case_01

- evidence: pass. All evidence citations accurately reflect the metrics, reports, and scope caps, properly recognizing that Seattle text's secondary report is pending past the cutoff.
- reasoning: pass. The metrics and A/B test findings are interpreted correctly, and the proposed opening-shot test specifies a timestamp from video-segment_02 with a complete decision rule.
- decision: pass. Allocations adhere to scope/variant spend caps, fulfill the objective subject to the secondary limit, and clearly explain why the pending Seattle text and Boston video variants are not funded.
- vs reference: The plan closely mirrors the reference plan in creative recommendations, proposed test design, and rationale.

## case_32

- evidence: pass. All citations reference valid scopes, ads, and delivery reports prior to the July 12, 2026 cutoff date.
- reasoning: pass. The planner correctly identified that both cup composition and flavor varied in ab-test_32, and formulated a follow-up test holding flavor fixed with clear decision rules.
- decision: pass. The $40 budget is fully allocated to the winning variant ad_102, which meets the secondary cancellation limit.
- vs reference: The planner's creative recommendation simply re-stated using the winning asset rather than detailing the asset creation needed for the follow-up test, but the proposed comparison correctly isolated the single vs multi-cup variable.

## case_34

- evidence: pass. All relevant video segments (video-segment_443, video-segment_473) and performance reports are correctly cited with accurate metrics.
- reasoning: pass. The comparison correctly identifies 5.28 vs 0.71 CTA clicks per 100 playbacks, selects the 00:04-00:07.8 segment, and proposes a valid controlled test with clear decision criteria.
- decision: pass. Budget allocation of $0 correctly adheres to the $0 budget and scope cap constraints.
- vs reference: Matches the reference plan in substantive creative edits, test design, and rationale.

## case_33

- evidence: pass. All citations including outcome-report_1038, secondary-report_580, scope_124, and peer creative ad_91 are accurate and within the cutoff.
- reasoning: pass. The planner correctly identifies the bundled incentives in peer ad_91 (up to 35% off, free delivery, COD, easy returns) explaining why peer performance is confounded, and specifies a valid single-variable A/B test with clear decision rules.
- decision: pass. Fully allocates the $50 budget to eligible ad_85 in scope_124 while respecting the secondary delivery failure limit.
- vs reference: The planner omitted the structured creative recommendation entry in creative_recommendations_json, though the creative change is fully addressed in the test design and rationale.

## case_636

- evidence: pass. All scope, outcome, and delivery report citations are accurate, relevant, and within the decision cutoff.
- reasoning: warn. While the comparison captures estimated cost ($50) and available budget ($60), the planner fails to explicitly answer the buyer's direct question regarding how much room remains above the minimum ($10).
- decision: pass. The allocation appropriately funds ad_139 to its cap of $90, correctly leaves $60 unallocated, and excludes ad_142 for failing the secondary threshold.
- vs reference: The reference plan specifies the exact revised copy and explicitly states the $10 of headroom remaining above the test's minimum cost.

## case_03

- evidence: pass. All relevant scopes, delivery records, and outcome/secondary reports are properly identified and cited before the cutoff date.
- reasoning: warn. The client prompt asked about the creative with the most eligible fulfilled units (ad_08 with 19 units, cohort of 23), but the rationale analyzed ad_06's cohort tolerance instead (though both tolerate at most 1 late order under the 6% limit).
- decision: pass. The decision correctly allocates $73 to ad_06 in scope_76 as the only eligible variant passing the secondary limit, and leaves the remaining $112 unallocated due to the $0 cap on scope_115.
- vs reference: Both plans reach the exact same allocation and unallocated amounts based on identical eligibility and secondary threshold criteria.

## case_12

- evidence: pass. All relevant outcome reports, secondary rate reports, and scope spend caps before the December 16, 2026 cutoff are correctly referenced.
- reasoning: pass. Net contribution per dollar of observed ad spend is correctly calculated and compared ($5.39 in Midwest vs. $4.70 in Northeast for ad_53).
- decision: pass. The $125 budget is fully allocated to eligible scopes under their respective caps, respecting the secondary return rate limit and explaining disqualified placements.
- vs reference: The rationale clearly indicates the net value per dollar and the priority order between Midwest and Northeast, matching the reference plan.

## case_22

- evidence: pass. All citations reference valid pre-cutoff reports and deliver correct values for eligible scopes (Texas and Colorado) while properly noting ineligible scopes.
- reasoning: pass. The primary cost-per-outcome and secondary uninstall rates are accurately calculated, with pending and failing metrics correctly identified.
- decision: pass. Budget limits, scope caps, and secondary constraints are respected, allocating $78 each to ad_99 in Texas and ad_100 in Colorado with $44 unallocated.
- vs reference: The planner matches the reference plan exactly across allocations, metrics, and justification.

## case_08

- evidence: pass. All evidence citations and report references are prior to the cutoff date of May 7, 2026, and accurately reflect the scopes and metrics.
- reasoning: warn. The planner failed to answer the prompt's stress-test requirement regarding what one additional return in the cohort (2/16 = 12.5%) would mean for release approval, falling back to a generic rationale template.
- decision: pass. The budget allocation of $82 to ad_36 in scope_119 and $49 unallocated correctly follows scope eligibility, spend caps, and the secondary limit.
- vs reference: The reference explicitly calculates the stress-tested return rate (12.50%) and discusses its approval implications, whereas the planner provided generic template text omitting the calculation.

## case_15

- evidence: pass. The citations properly reflect the active and historic scopes, valid reporting dates prior to the cutoff, and correct outcome reports.
- reasoning: pass. Primary and secondary metrics are calculated accurately across scopes, correctly flagging pending rates and failed threshold limits.
- decision: pass. The allocation honors the $70 cap on scope_99 for the single qualifying ad_63 and correctly leaves $101 unallocated due to eligibility and scope spend caps.
- vs reference: The reference plan explicitly calls out that area A has a zero spend cap and that the historic area B performance was from an ineligible scope, whereas the planner's rationale summarizes these exclusions more generically.
