# Data Deletion Audit: Finding Leftover Personal Data

Python · data quality · data auditing

🏆 **Final rank: #301 of 4,094 participants (top 8%)** · HackerRank Orchestrate, October 2026 (24-hour hackathon) · Certificate of Achievement, verified by HackerRank

When someone asks a company to delete their data (for example, under GDPR), it has to be removed from every system, including databases, backups, logs and documents. This audit checks whether each deletion request was really completed, or whether copies of the person's data were left behind.

## Results

I audited 518 deletion requests in a test dataset:

| Outcome | Requests |
|---|---:|
| Incomplete, personal data still present | 354 (68%) |
| Complete | 154 |
| Not a deletion request | 10 |

I also checked the method against 32 sample cases with known answers:

| Measure | Score |
|---|---:|
| Deletion status correct | **100%** |
| F1 on finding the right cleanup steps (1.0 is perfect) | **0.984** |
| Exact order of the steps | **84.4%** |

These sample results came from the rules alone, without AI. All 5 extra test cases I wrote also passed.

## The data

The evidence came from 6 source types: SQL databases, JSON exports, logs, text notes, PDFs and screenshots. The logs alone came in five different formats.

## How I analyzed it

1. **Standardized the records.** Every source was turned into the same simple format, showing which system, which record, its state, and whether personal data was exposed.
2. **Matched each person across systems.** I used their ID and their current and past emails and phone numbers, so older copies weren't missed.
3. **Compared primary and replica tables.** This showed "ghost" copies, where a record deleted from the main database was still in its copy.
4. **Followed the data between systems.** In one example, a sync job had recreated a search entry that was already deleted.
5. **Used only valid evidence.** Only records dated between the deletion request and the audit date counted. A "SUCCESS" message in a log was treated as a claim that still needed checking.
6. **Listed what was left to do.** The company's deletion rules decided whether each record should be deleted, redacted, anonymized or kept, and in what order.

## What I learned

- Most of the work was cleaning. Different file types had to be in one consistent format before I could compare anything.
- Clear rules handled exact matching reliably and made the results easy to explain.
- Step order was the weakest score (84.4%), so I would improve that next.
- From the judges' feedback, missing or unreadable evidence should stop a request from being marked complete.

## My role

I studied the problem and the evidence, decided the matching and checking rules, and tested the results on the sample cases to find and fix weak spots. The code was built with Claude Code, an AI coding assistant, and AI also helped read request text and screenshots.

The code and the steps to run it are in the [code folder](./code). The dataset belongs to HackerRank, so it isn't included here. It is in the [official starter repo](https://github.com/interviewstreet/hackerrank-orchestrate-october26).

![HackerRank Orchestrate Certificate of Achievement](certificate.png)
