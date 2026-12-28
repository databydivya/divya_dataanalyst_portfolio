# Google Merchandise Store Sales Analysis (GA4 + BigQuery)

**Tools:** BigQuery (SQL), Google Analytics 4 data, Data Studio (formerly Looker Studio), Google Sheets

An analysis of three months of website activity from Google's online store, 1 November 2020 to 31 January 2021. I looked at when sales peaked, where shoppers dropped out before buying, and whether the purchase data could be trusted.

**[View the live dashboard](https://datastudio.google.com/reporting/b716e2ce-3608-4bc7-8ac3-e40e64d482f8)**

![Dashboard](dashboard.png)

## Results

| Visitors | Sessions | Orders | Revenue | Average order |
|---|---|---|---|---|
| 270,154 | 360,129 | 4,451 | $307,640 | $69.12 |

### Most shoppers leave before adding to cart

| Step | Visitors | Continued from the step before |
|---|---|---|
| Viewed a product | 61,252 | |
| Added to cart | 12,539 | 20.5% |
| Began checkout | 5,656 | 45.1% |
| Purchased | 2,915 | 51.5% |

Only 4.8% of people who viewed a product completed every step.

### Sales peaked around the holidays

More than half of the revenue came in the four weeks from 23 November to 20 December. The best single day was Cyber Monday, 30 November, with $11,956.

### Clothing sells best

The Google Zip Hoodie F/C brought in the most revenue ($10,488), followed by the navy crewneck sweatshirt ($9,878). Nine of the top 10 products by revenue were clothing.

### Device made little difference

Mobile visitors bought about as often as desktop visitors (1.68% vs. 1.60%). Visitors from referral links bought slightly more often than visitors from organic search (1.86% vs. 1.53%).

## Problems I found in the data

The data has 5,692 purchase events, but only 4,451 are separate orders with an order ID. Counting every event would have overstated orders by 28%.

- 906 purchases had no order ID, and another 335 were repeat records of the same order.
- 456 purchases worth $31,817 had revenue but no order ID, almost all from 1 to 11 November. The dashboard shows them separately because they can't be checked for duplicates.
- In the week of 25 January, 240 of 343 purchases (70%) had no order ID and no revenue. At least part of the January drop in sales is missing data.

## What I would suggest

1. Look at the product pages first. Four out of five product viewers never add anything to the cart, the largest loss in the funnel.
2. Set up a daily alert for purchases without an order ID or revenue, so a tracking problem is caught within a day.
3. Plan stock and promotions for late November to mid-December, starting with hoodies and sweatshirts.

## Limits

- This is Google's public sample data, and some values are hidden for privacy.
- Each visitor is counted once, under the first device and traffic source recorded.
- Three months of data can't show whether the holiday peak repeats every year.

## Files

| File | What it does |
|---|---|
| [1_build_tables.sql](./1_build_tables.sql) | Removes duplicate orders and builds the summary tables |
| [2_results.sql](./2_results.sql) | Lists all the results in one place |
| [3_check_missing_ids.sql](./3_check_missing_ids.sql) | Counts purchases with no order ID or revenue, by week |
| [4_daily_for_dashboard.sql](./4_daily_for_dashboard.sql) | Prepares the daily numbers for the dashboard |

Data source: `bigquery-public-data.ga4_obfuscated_sample_ecommerce`

The SQL was written with the help of an AI assistant. I ran the queries in BigQuery, checked the results and built the dashboard.
