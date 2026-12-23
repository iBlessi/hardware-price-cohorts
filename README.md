# hardware-price-cohorts

**Live price trackers (all 7 families):** [GPU Index](https://techfuelhq.com/data/gpu-price-index/) · [RAM $/GB](https://techfuelhq.com/data/ram-price-index/) · [SSD $/TB](https://techfuelhq.com/data/ssd-price-index/) · [HDD $/TB](https://techfuelhq.com/data/hdd-price-index/) · [CPU Index](https://techfuelhq.com/data/cpu-price-index/) · [OLED Monitors](https://techfuelhq.com/data/oled-monitor-price-index/) · [Mini PCs](https://techfuelhq.com/data/mini-pc-price-index/)

Dependency-free Python 3 CLI and CC BY 4.0 US retail hardware price dataset for **matched-cohort indexing** and **MAD-floored price-inflection detection**.

Variable-basket medians conflate price changes with SKU turnover: when the cheapest 2TB NVMe SSD or 8TB HDD goes out of stock, the basket median jumps even though no remaining SKU raised its price. `hwprice` tracks a pinned cohort inside each `method_version` era, refuses to carry forward missing members, and requires both the variable basket and the matched cohort to move together before confirming a spike or drop.

## Provenance and licensing

- Source code (`src/`, `tests/`): **MIT License** (`LICENSE`)
- Bundled datasets (`data/`): **Creative Commons Attribution 4.0 International (`CC BY 4.0`)** (`DATA-LICENSE-CC-BY-4.0.txt`)
- Dataset portal: [techfuelhq.com/data/](https://techfuelhq.com/data/)
- Archival replication DOI: [`10.5281/zenodo.25364755`](https://doi.org/10.5281/zenodo.25364755)
- Companion hardware corpus DOI: [`10.5281/zenodo.25391953`](https://doi.org/10.5281/zenodo.25391953)

No affiliate links, referral codes, or tracking parameters exist anywhere in this repository.

## Requirements and installation

Python 3.11 or newer. Zero third-party runtime dependencies.

```bash
git clone https://github.com/iBlessi/hardware-price-cohorts.git
cd hardware-price-cohorts
python -m pip install --no-deps .
```

Or run directly from the checkout:

```bash
PYTHONPATH=src python -m hwprice.cli list --data-dir data
```

## Bundled dataset inventory

| Family | Unit | Index days | Observations | Date range (UTC) | Method eras |
| --- | --- | ---: | ---: | --- | ---: |
| `gpu` | `pp_vs_msrp` | 47 | 355 | `2026-09-14..2026-12-22` | 4 |
| `ram` | `usd_per_gb` | 37 | 676 | `2026-08-30..2026-12-22` | 4 |
| `ssd` | `usd_per_tb` | 43 | 380 | `2026-09-29..2026-12-22` | 4 |
| `hdd` | `usd_per_tb` | 30 | 247 | `2026-11-20..2026-12-22` | 2 |
| `cpu` | `pp_vs_msrp` | 1 | 22 | `2026-12-22..2026-12-22` | 1 |
| `oled` | `pp_vs_list` | 1 | 26 | `2026-12-22..2026-12-22` | 1 |
| `minipc` | `pp_vs_list` | 1 | 25 | `2026-12-22..2026-12-22` | 1 |

Each family ships three CSV files in `data/`: `<family>-price-index.csv` (variable-basket daily medians), `<family>-price-index-matched.csv` (pinned-cohort daily series), and `<family>-price-observations.csv` (underlying model-level observations). `data/ram-price-correction-2026-10-11.json` documents the `cas-exact-v1` CAS-latency filter and the 47-row Corsair Vengeance RGB (`CMH`) relabeling audit.

## Methodology

### Matched-cohort index (`hwprice.cohort`)

1. **No cross-era bridging:** Series are partitioned into contiguous `method_version` eras. Each era receives its own pinned `basket_id`, `basket_members`, and `base_date` (`index_value_base100 = 100.00`).
2. **Order-invariant deduplication:** Multiple in-band rows for the same `(capture_date_utc, product_id)` collapse to the minimum unit value.
3. **No carry-forward or imputation:** If any pinned member lacks an in-band observation on a day, `median_value`, `index_value_base100`, and `cohort_gap_vs_published` are emitted blank and `members_missing_today` records the missing IDs.
4. **Cohort sensitivity statistic:** `cohort_gap_vs_published = (published_median - base_published_median) - (matched_median - base_matched_median)` inside the same era. Because medians are nonlinear, this statistic measures sensitivity to basket definition, not an additive causal decomposition.

### MAD-floored inflection detector (`hwprice.inflection`)

Inside the latest `method_version` era (minimum 3 days in the trailing 7-day window and 5 days in the prior 30-day reference window):

- Percentage/MSRP-delta series (`gpu`, `cpu`, `oled`, `minipc`) are rebased to `100 + pct` before computing relative changes so crossings near `0%` do not divide by zero.
- Robust scale is floored: `scale = max(1.4826 * MAD, 0.02 * ref_base)`, preventing flat series from producing `inf` z-scores.
- `PRICE_SPIKE_CONFIRMED` / `PRICE_DROP_CONFIRMED`: requires both the variable-basket and matched-cohort 7d-vs-ref moves to reach `>= +/-6.0%` in the same direction with `|robust_z| >= 2.5`.
- `COMPOSITION_SHIFT_WARNING`: emitted when the variable median moves `>= +/-5.0%` or eligible SKU count drops (`>= 2` SKUs and `>= 12%` of `products_queried`) while the matched cohort stays flat, below threshold, or incomplete.

## Usage examples

List bundled datasets:

```text
$ hwprice list --data-dir data
family   unit         days    obs range                    eras
----------------------------------------------------------------
gpu      pp_vs_msrp     47    355 2026-09-14..2026-12-22      4
ram      usd_per_gb     37    676 2026-08-30..2026-12-22      4
ssd      usd_per_tb     43    380 2026-09-29..2026-12-22      4
hdd      usd_per_tb     30    247 2026-11-20..2026-12-22      2
cpu      pp_vs_msrp      1     22 2026-12-22..2026-12-22      1
oled     pp_vs_list      1     26 2026-12-22..2026-12-22      1
minipc   pp_vs_list      1     25 2026-12-22..2026-12-22      1
```

Run inflection detection across the bundled series:

```text
$ hwprice detect --data-dir data
alerts=1 confirmed=0 composition_warnings=1
family   status                       var_7d%  mat_7d%   rob_z  days
--------------------------------------------------------------------
gpu      normal                         +0.21    -0.65   +0.11    18
ram      normal                         +0.00    +0.00   +0.00    18
ssd      normal                         +0.00    -3.55   +0.00    18
hdd      COMPOSITION_SHIFT_WARNING      +5.07    -1.44   +2.36    18
cpu      insufficient_history               -        -       -     1
oled     insufficient_history               -        -       -     1
minipc   insufficient_history               -        -       -     1
```

On the latest `hdd` era, the variable basket moved `+5.07%` over the trailing 7 days while the fixed 6-drive cohort moved `-1.44%`. The detector flags `COMPOSITION_SHIFT_WARNING` instead of a confirmed price spike.

Audit variable-vs-matched drift across every historical era:

```text
$ hwprice audit --data-dir data --families ssd,hdd
family  era                                        days    pub_d    mat_d      gap miss
----------------------------------------------------------------------------------------
ssd     ssd-usd-per-tb-newegg-direct-v3              11   -11.00   -11.00    +0.00    0
ssd     ssd-usd-per-tb-newegg-affiliate-feed-v1       9    -5.00    +0.00    -5.00    0
ssd     ssd-usd-per-tb-newegg-affiliate-feed-v2       5   +35.00    +3.25   +31.75    0
ssd     ssd-usd-per-tb-newegg-affiliate-feed-v3      18   +13.75    -6.25   +20.00    6
hdd     hdd-usd-per-tb-newegg-affiliate-feed-v1      12    -1.56    +0.00    -1.56    0
hdd     hdd-usd-per-tb-newegg-affiliate-feed-v2      18    +2.81    +0.00    +2.81    0
```

Rebuild matched-cohort CSV and JSON files into a directory:

```bash
hwprice index --data-dir data --out-dir out --families all
```

Pass `--evidence-root <dir>` if you maintain external per-day `summary.json` capture receipts containing `band_status` and sanity-range exclusion counts.

## Limitations

- Historical `method_version` labels and `seller` fields preserve exact capture provenance (including earlier retailer catalog eras); they are preserved unmodified for reproducibility.
- Raw per-day capture receipts (`summary.json`) used to populate `band_excluded_count` are not bundled in this repository. Without `--evidence-root`, `hwprice index` emits `0` for `band_excluded_count` while reproducing every other column (`median_value`, `index_value_base100`, `members_missing_today`, `cohort_gap_vs_published`) identically against the bundled matched CSVs.
- The `cpu`, `oled`, and `minipc` series contain a single capture day (`2026-12-22`) and therefore report `insufficient_history`.
- Catalog-feed rows do not identify marketplace vs first-party seller on listings recorded as `(seller not stated)`.

## Testing

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
