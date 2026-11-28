import polars as pl
from helpers.frames import build_record_frame
from helpers.jumps import find_jump_rows
from helpers.parameters import parameters

CHEAP_PRICE = parameters().data_quality.cheap_price


def find_longest_unchanged_runs(prices: pl.DataFrame) -> pl.DataFrame:
    """Find the longest run of identical daily prices of each asset.

    Returns:
        One row per asset with the longest run length.

    """
    run_id = pl.col("price").rle_id().over("name").alias("run_id")
    runs = prices.sort("name", "date").with_columns(run_id).group_by("name", "run_id").agg(pl.len().alias("length"))

    return runs.group_by("name").agg(pl.col("length").max().alias("longest_run"))


def calculate_unchanged_daily_share(prices: pl.DataFrame) -> float:
    """Find the share of daily prices equal to the previous observed daily price.

    Returns:
        The share of unchanged days.

    """
    change = pl.col("price").diff().over("name")
    ordered = prices.sort("name", "date")

    return ordered.select((change == 0).mean()).item()


def audit_stale_prices(prices: pl.DataFrame) -> pl.DataFrame:
    """Measure the runs of identical daily prices.

    Returns:
        One row with the unchanged share, the longest run, and the count of assets over the run limit.

    """
    max_days = parameters().clean.max_unchanged_days
    longest_run = pl.col("longest_run")

    runs = find_longest_unchanged_runs(prices).select(
        longest_run.max().alias("longest_unchanged_run"),
        (longest_run > max_days).sum().alias(f"assets_with_run_over_{max_days}_days"),
    )

    share = build_record_frame({"unchanged_daily_share": calculate_unchanged_daily_share(prices)})

    return pl.concat([share, runs], how="horizontal_extend")


def calculate_audit_daily_shares(prices: pl.DataFrame) -> pl.DataFrame:
    """Measure the share of cleaned rows with each kind of value.

    Returns:
        One row with the return and source shares, the zero and capped return counts, and the missing rarity share.

    """
    returns = pl.col("return")
    cap = parameters().clean.return_cap

    return prices.select(
        returns.is_null().mean().alias("rows_without_return_share"),
        (pl.col("composite_price").count() / pl.len()).alias("composite_price_share"),
        (pl.col("buff_price").count() / pl.len()).alias("buff_price_share"),
        (pl.col("rarity").is_null().sum() / pl.len()).alias("missing_rarity_share"),
        (returns == 0.0).sum().alias("zero_returns"),
        (returns == cap).sum().alias("capped_returns"),
    )


def calculate_audit_metrics(counts: pl.DataFrame, prices: pl.DataFrame) -> pl.DataFrame:
    """Calculate the cleaning diagnostics from the stage counts and the cleaned prices.

    Returns:
        One row with the cleaning diagnostics.

    """
    stage_counts = counts.with_columns(
        (pl.col("snapshot_days") - pl.col("usable_days")).alias("dropped_days"),
        (pl.col("selected_daily_rows") - pl.col("valid_rows")).alias("bounds_removed_rows"),
    ).drop("usable_days")

    jumps = find_jump_rows(prices).select(
        pl.len().alias("daily_jumps"),
        pl.col("reversed").sum().alias("reversed_jumps"),
    )

    cleaned_facts = prices.select(
        pl.len().alias("cleaned_rows"),
        pl.col("name").n_unique().alias("cleaned_assets"),
    )

    cheap_assets = (
        prices.group_by("name")
        .agg(pl.col("price").mean().alias("mean_price"))
        .select((pl.col("mean_price") < CHEAP_PRICE).sum().alias("assets_below_one"))
    )

    return pl.concat(
        [
            stage_counts,
            audit_stale_prices(prices),
            calculate_audit_daily_shares(prices),
            cleaned_facts,
            jumps,
            cheap_assets,
        ],
        how="horizontal_extend",
    )
