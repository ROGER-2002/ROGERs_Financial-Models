# Fund benchmark mapping guide

## Why this mapping matters

Benchmark-relative measures such as Information Ratio, Tracking Error, Alpha, Beta, and drawdown versus benchmark are only meaningful when the selected index represents the scheme's mandate. A fund category alone may not be enough to identify the scheme's disclosed benchmark.

## Sources to use

Use the fund's current Scheme Information Document (SID), Key Information Memorandum (KIM), or official factsheet to record its disclosed benchmark. Check the document's effective date and keep the previous mapping when the benchmark changes. AMFI's first-tier benchmark list is a category-level reference; it does not replace the scheme disclosure when the scheme has an applicable disclosed benchmark.

## Mapping fields

Maintain one effective-dated row per scheme and plan with these fields:

| Field | Purpose |
| --- | --- |
| `scheme_id` | Stable scheme key from the fund master |
| `scheme_name` | Readable name for review |
| `category` | Canonical scheme category |
| `plan_type` | Direct or Regular; retain both separately |
| `benchmark_id` | Canonical ID matching the prepared index series |
| `benchmark_tier` | First tier or optional second tier |
| `series_type` | TRI or PRI; do not mix variants silently |
| `effective_from`, `effective_to` | Mapping validity window |
| `source_title`, `source_url`, `source_date` | Evidence and effective document date |
| `mapping_status` | `Verified`, `Needs review`, or `Unmapped` |
| `reviewed_by`, `reviewed_at` | Review trail |

Do not fill a mapping by guessing from category names. Leave it `Unmapped` when the disclosure or a compatible index series is unavailable.

## Index return conventions

- Prefer the Total Return Index (TRI) when comparing mutual-fund performance because it includes distributions as defined by the index provider.
- Use a Price Return Index (PRI) only when the required TRI is unavailable for that exact index and period. Label the limitation clearly and follow the applicable official methodology for any PRI-to-TRI transition.
- Keep similarly named indexes distinct. For example, Midcap 150 and LargeMidcap 250 represent different universes and must not be substituted for one another.
- For hybrid, multi-asset, and debt schemes, verify the prescribed benchmark or disclosed composite weights. A broad equity index is not a suitable default for every such scheme.
- Compare fund and benchmark at aligned dates and the same selected weekly, monthly, quarterly, or yearly frequency.

## Mapping workflow

1. Start from the scheme master and retain each scheme's stable ID, category, and plan.
2. Find the latest official scheme document and identify the benchmark and any disclosed composite weights.
3. Record the exact index variant, TRI/PRI convention, source, effective date, and review status.
4. Confirm that a matching benchmark series exists and covers the requested measurement period.
5. Review exceptions: renamed schemes, merged schemes, benchmark changes, composite benchmarks, and missing history.
6. Only use `Verified` mappings in automatically benchmarked views. Keep manual research overrides visibly labelled as overrides.

## Official reference

SEBI's [Master Circular for Mutual Funds](https://www.sebi.gov.in/legal/master-circulars/mar-2026/master-circular-for-mutual-funds_100491.html) explains category- and strategy-aligned benchmark selection, first- and second-tier benchmarking, and use of TRI for scheme performance comparison. Check for subsequent circulars before production use.

