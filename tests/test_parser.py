import json
import sys
from pathlib import Path

import pandas as pd
import pytest

from logmind.agents.parser import mask, normalize_level, parse_files
from logmind.formats import DATASETS
from logmind.metrics import compute_metrics
from logmind.schemas import LEVELS, Event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import make_synthetic as ms  # noqa: E402


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    out = tmp_path_factory.mktemp("parsed")
    log_path, truth_path = ms.generate(out / "raw", seed=7)
    summary = parse_files("synthetic", [log_path], out / "art", "synthetic", chunk_lines=20_000)
    events = pd.read_parquet(out / "art" / "events.parquet")
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    return summary, events, truth


def test_every_synthetic_line_parses(synthetic):
    summary, events, truth = synthetic
    assert summary.lines_failed == 0
    assert summary.lines_parsed == truth["line_count"] == len(events)
    assert summary.services == sorted(truth["services"])


def test_line_numbers_survive_chunking(synthetic):
    _, events, _ = synthetic
    assert events["line_no"].tolist() == list(range(len(events)))


def test_timestamps_are_utc(synthetic):
    _, events, _ = synthetic
    assert str(events["timestamp"].dt.tz) == "UTC"


def test_rows_match_event_schema(synthetic):
    _, events, _ = synthetic
    for row in events.head(50).to_dict("records"):
        Event.model_validate({k: (None if pd.isna(v) else v) for k, v in row.items()})


def test_success_and_failure_get_different_templates(synthetic):
    _, events, _ = synthetic
    gw = events[events["service"] == "gateway"]
    ok = set(gw.loc[gw["status"] == 200, "template_id"])
    bad = set(gw.loc[gw["status"] == 503, "template_id"])
    assert ok and bad and not ok & bad


def test_numbers_and_ids_extracted(synthetic):
    _, events, _ = synthetic
    beats = events[events["message"].str.startswith("heartbeat")]
    assert beats["cpu"].notna().all() and beats["mem"].notna().all()
    reqs = events[events["message"].str.startswith("trace=")]
    assert reqs["entity"].notna().all()
    assert reqs["latency_ms"].notna().mean() > 0.99


def test_mask():
    s = pd.Series(["blk_-123 from 10.0.0.1:50010 size 42 at jk2_init() v2"])
    assert mask(s)[0] == "<BLK> from <IP> size <NUM> at jk2_init() v2"


@pytest.mark.parametrize("raw", ["INFO", "info", "WARNING", "warn", "error", "notice", "FATAL"])
def test_normalize_level_returns_known_level(raw):
    assert normalize_level(raw) in LEVELS


def test_levels_map_sensibly():
    assert normalize_level("WARNING") == normalize_level("warn") == "WARN"
    assert normalize_level("error") == "ERROR"
    assert normalize_level("Info") == "INFO"


@pytest.mark.parametrize("dataset", ["hdfs_2k", "openstack_2k", "apache_2k"])
def test_loghub_samples_parse(dataset, tmp_path):
    fmt, files = DATASETS[dataset]
    if not all(f.exists() for f in files):
        pytest.skip("Loghub samples not in data/raw")
    s = parse_files(fmt, files, tmp_path, dataset)
    assert s.lines_parsed / s.lines_total > 0.99
    assert 5 <= s.templates < 300


def test_metrics_see_spike_and_failure(synthetic):
    _, events, _ = synthetic
    m = compute_metrics(events)
    gw = m[m["service"] == "gateway"].set_index("window_start")
    minute = (gw.index - ms.START).total_seconds() / 60
    base = gw.loc[(minute >= 20) & (minute < 40), "events"].mean()
    spike = gw.loc[(minute >= ms.SPIKE_START_MIN) & (minute < ms.SPIKE_END_MIN), "events"].mean()
    assert spike > 3 * base
    assert gw.loc[(minute >= ms.SPIKE_START_MIN) & (minute < ms.SPIKE_END_MIN),
                  "error_rate"].max() == 0
    db = m[m["service"] == "db"].set_index("window_start")
    db_min = (db.index - ms.START).total_seconds() / 60
    assert db.loc[db_min >= ms.FAILURE_MIN, "error_rate"].mean() > 0.1
    assert len(m) == 4 * ms.DURATION_MIN  # every service has every window
