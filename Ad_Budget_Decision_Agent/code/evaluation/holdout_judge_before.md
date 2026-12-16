# Held-out sample review (gemini-3.8-flash judge)

Second opinion on 10 held-out samples. These samples were seen during development, so this is a check on text quality, not an unbiased score.

| Case | Type | Alloc match | Evidence | Reasoning | Decision | Creative | Tests | Rationale | Overall |
| --- | --- | --- | --- | --- | --- | ---: | ---: | ---: | --- |
| case_01 | completed A/B + proposed test with timestamp + creative | True | pass | pass | pass | 1 | 2 | 2 | pass |
| case_32 | completed A/B with element-credit claim + follow-up test | True | pass | fail | pass | 1 | 1 | 1 | fail |
| case_34 | creative edit with video timestamp + proposed test | True | warn | fail | pass | 1 | 0 | 1 | fail |
| case_33 | peer benchmark + creative edit + proposed test | True | pass | warn | pass | 1 | 0 | 1 | warn |
| case_636 | test slot: per-arm cost, room above the minimum | True | pass | warn | pass | 1 | 1 | 1 | warn |
| case_03 | max_confirmed_outcomes objective + forecast | True | pass | pass | pass | 2 | 2 | 2 | pass |
| case_12 | net_value objective (gross minus spend) | True | pass | warn | pass | 2 | 2 | 1 | warn |
| case_22 | peer benchmark with a comparison | True | pass | pass | pass | 1 | 2 | 2 | pass |
| case_08 | cost_per_outcome with forecast | True | pass | pass | pass | 2 | 2 | 2 | pass |
| case_15 | cost_per_outcome with a comparison question | True | pass | pass | pass | 2 | 2 | 2 | pass |

## case_01

- evidence: pass. All cited reports and deliveries are accurate, within the cutoff date, and properly document the metrics and operational cap.
- reasoning: pass. Metrics match the reports, the proposed opening-shot test specifies a timestamp with a proper decision rule, and the pending status of Seattle text ad is correctly interpreted.
- decision: pass. The allocation honors the $55 placement cap on ad_12 in Boston and $110 scope cap in Seattle, correctly excluding variants that failed or had pending secondary limits.
- vs reference: Planner identified the 3-second transition point from segment data but cited segment_01 rather than segment_02's specific 'Order ahead' on-screen copy.

## case_32

- evidence: pass. All citations reference valid records prior to the cutoff date, correctly citing outcome and secondary reports for both ads.
- reasoning: fail. The client asked for a follow-up test to isolate the single-cup framing claim, but the proposed comparison varies the featured flavor while holding cup composition fixed, failing to test framing.
- decision: pass. The allocation funds the top-performing ad_102 with $40, satisfies the secondary cancellation threshold, and explains why ad_101 was not funded.
- vs reference: The reference plan isolates framing by testing a 1-cup vs 2-cup oolong still and notes the original test confounded cup count with flavor, whereas the planner varied flavor and incorrectly credited framing.

## case_34

- evidence: warn. The planner cited video-segment_444 instead of video-segment_473, omitting the actual pickup-time selector segment from the evidence refs.
- reasoning: fail. The planner failed to compute and compare the explicit CTA clicks per 100 playbacks (0.71 vs 5.28), misidentified the pickup selector timestamp as 00:03.00, and omitted the requested structured test from comparisons_json.
- decision: pass. Correctly allocated $0 in line with the spend cap and accurately reported primary and secondary performance for ad_13.
- vs reference: The planner pointed to video-segment_444 rather than the 4–7.8s selector segment (video-segment_473), failed to report numerical playback click rates, and left comparisons_json empty.

## case_33

- evidence: pass. The citations correctly reference ad_85, ad_91, scope_124, and the supporting outcome and secondary reports within the cutoff date.
- reasoning: warn. The client explicitly requested an approved delivery-message test, but comparisons_json was left completely empty without defining test arms, held-fixed variables, or decision rules.
- decision: pass. The $50 budget is correctly allocated to eligible ad_85 in scope_124, satisfying the secondary delivery failure threshold.
- vs reference: The planner correctly identified the bundled incentives in peer ad_91, but failed to include the proposed test structure in comparisons_json.

## case_636

- evidence: pass. All citations, metrics, and scopes correctly match the provided evidence records prior to the cutoff.
- reasoning: warn. The prompt explicitly asked to tell the buyer how much room remains above the experiment's minimum ($10 above the $50 minimum for two arms), which the planner omitted from the rationale due to a template fallback.
- decision: pass. Correctly allocated $90 to ad_139 up to its rollout cap, left $60 unallocated, and disqualified ad_142 for failing the secondary metric threshold.
- vs reference: The planner structured a valid A/B test with appropriate metrics, but used ad_187's copy and failed to explicitly mention the $10 headroom remaining above the test minimum in the rationale.

## case_03

- evidence: pass. All cited reports and scope definitions are prior to the December 11 cutoff and correctly correspond to the evidence records.
- reasoning: pass. Primary outcomes and secondary late gift fulfillment rates are accurately computed, correctly identifying ad_06 as the only eligible option meeting the 6% limit.
- decision: pass. The allocation fully respects the $73 cap on scope_76, correctly sets unallocated budget to $112 given the $0 cap on scope_115, and eliminates non-compliant variants.
- vs reference: Both plans reach identical allocations and correctly identify ad_06 in scope_76 as the only qualifying placement meeting the secondary constraint.

## case_12

- evidence: pass. All eligible and ineligible scope records and delivery/outcome reports are correctly cited prior to the December 16, 2026 cutoff.
- reasoning: warn. The planner failed to compute and display net contribution per dollar of observed ad spend ($5.39 vs $4.70) or explicitly specify the inventory reservation order requested by the client.
- decision: pass. The $125 budget is accurately allocated across the winning ad_53 scopes adhering to scope caps, and non-funded variants correctly document failing or pending secondary constraints.
- vs reference: The planner omitted the per-dollar efficiency calculation and explicit booking priority between Midwest and Northeast found in the reference rationale.

## case_22

- evidence: pass. All cited scopes, outcome reports, delivery records, and secondary reports accurately reflect the data before the cutoff date.
- reasoning: pass. Metrics and secondary threshold determinations are accurately evaluated across all variants in Texas and Colorado.
- decision: pass. The allocation perfectly matches the reference plan, adhering to spend caps, eligibility, and the secondary threshold while accounting for unallocated budget.
- vs reference: Planner generated creative retention recommendations where the reference left the field empty, but the underlying decision logic and allocations are identical.

## case_08

- evidence: pass. All citations accurately reflect the evidence records, scopes, caps, and cutoff dates without introducing post-cutoff data.
- reasoning: pass. The stress test is calculated correctly (from 1/16 = 6.25% to 2/16 = 12.5%), correctly concluding that exceeding the 9% secondary limit would block release approval, while accounting for the $49 unallocated.
- decision: pass. The plan selects the sole eligible variant meeting the secondary limit in Mumbai up to the scope cap of $82, leaving $49 unallocated.
- vs reference: Matches reference plan calculations, allocation amounts, and rationale substance exactly.

## case_15

- evidence: pass. All citations reference valid scopes, outcomes, and secondary metrics prior to the September 20 cutoff.
- reasoning: pass. The metrics accurately identify scope_99 as the bookable audience in area B and clearly explain the disqualifications for area A ($0 spend cap) and the archived scopes.
- decision: pass. The allocation honors the $70 cap on scope_99, respects the secondary rejection rate threshold, and leaves $101 unallocated as required.
- vs reference: Matches the reference plan on allocation, metrics evaluation, and explanation of excluded scopes.
