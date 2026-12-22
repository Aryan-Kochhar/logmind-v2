"""Turn events.parquet into per-service health numbers for fixed time windows.

Every service gets a row for every window between the first and last event, even
when it logged nothing. A service going silent can itself be a warning sign, so
empty windows are kept with zero counts instead of being dropped.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from logmind.schemas import ERROR_LEVELS

WINDOW = "1min"
COLUMNS = ["timestamp", "service", "level", "template_id", "latency_ms", "cpu", "mem"]


def compute_metrics(events: pd.DataFrame, window: str = WINDOW) -> pd.DataFrame:
    ev = events[COLUMNS].copy()
    ev["window_start"] = ev["timestamp"].dt.floor(window)
    ev["is_error"] = ev["level"].isin(ERROR_LEVELS)
    ev["is_warn"] = ev["level"].eq("WARN")

    g = ev.groupby(["service", "window_start"])
    out = pd.DataFrame({
        "events": g.size(),
        "errors": g["is_error"].sum(),
        "warns": g["is_warn"].sum(),
        "templates": g["template_id"].nunique(),
        "latency_p95_ms": g["latency_ms"].quantile(0.95),
        "cpu_mean": g["cpu"].mean(),
        "mem_mean": g["mem"].mean(),
    })

    windows = pd.date_range(ev["window_start"].min(), ev["window_start"].max(), freq=window)
    full = pd.MultiIndex.from_product(
        [sorted(ev["service"].unique()), windows], names=["service", "window_start"]
    )
    out = out.reindex(full)
    for col in ("events", "errors", "warns", "templates"):
        out[col] = out[col].fillna(0).astype("int64")
    out["error_rate"] = (out["errors"] / out["events"].where(out["events"] > 0)).fillna(0.0)
    return out.reset_index()


def metrics_for_dataset(dataset: str, artifacts: Path = Path("artifacts")) -> pd.DataFrame:
    folder = artifacts / dataset
    events = pd.read_parquet(folder / "events.parquet", columns=COLUMNS)
    metrics = compute_metrics(events)
    metrics.to_parquet(folder / "metrics.parquet", index=False)
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Compute per-service window metrics")
    parser.add_argument("--dataset", required=True)
    args = parser.parse_args()
    m = metrics_for_dataset(args.dataset)
    print(f"{args.dataset}: {len(m)} rows, {m['service'].nunique()} services, "
          f"{m['window_start'].nunique()} windows")


if __name__ == "__main__":
    main()
