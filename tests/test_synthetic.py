import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import make_synthetic as ms  # noqa: E402


@pytest.fixture(scope="module")
def dataset(tmp_path_factory):
    out = tmp_path_factory.mktemp("synth")
    log_path, truth_path = ms.generate(out, seed=7)
    lines = log_path.read_text(encoding="utf-8").splitlines()
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    return log_path, lines, truth


def minute_of(line: str) -> float:
    hh, mm, ss = line[11:19].split(":")
    return (int(hh) - ms.START.hour) * 60 + int(mm) + int(ss) / 60


def db_mem_at(lines, lo, hi):
    vals = [float(re.search(r"mem=([\d.]+)", ln).group(1))
            for ln in lines if " db heartbeat " in ln and lo <= minute_of(ln) < hi]
    return sum(vals) / len(vals)


def test_same_seed_same_file(dataset, tmp_path):
    log_path, _, _ = dataset
    again, _ = ms.generate(tmp_path, seed=7)
    assert again.read_bytes() == log_path.read_bytes()


def test_truth_matches_line_count(dataset):
    _, lines, truth = dataset
    assert truth["line_count"] == len(lines)
    assert truth["failure"]["root_cause_service"] == "db"


def test_lines_are_sorted(dataset):
    _, lines, _ = dataset
    stamps = [ln[:24] for ln in lines]
    assert stamps == sorted(stamps)


def test_no_timeouts_before_leak(dataset):
    _, lines, _ = dataset
    early = [ln for ln in lines if "query timeout" in ln and minute_of(ln) < ms.LEAK_ONSET_MIN]
    late = [ln for ln in lines if "query timeout" in ln and minute_of(ln) >= ms.FAILURE_MIN]
    assert early == []
    assert len(late) > 50


def test_db_memory_rises_after_onset(dataset):
    _, lines, _ = dataset
    before = db_mem_at(lines, 0, ms.LEAK_ONSET_MIN)
    at_failure = db_mem_at(lines, ms.FAILURE_MIN - 2, ms.FAILURE_MIN + 2)
    assert before < 60
    assert at_failure > 85


def test_spike_is_loud_but_harmless(dataset):
    _, lines, _ = dataset

    def gateway_stats(lo, hi):
        reqs = [ln for ln in lines if " gateway trace=" in ln and lo <= minute_of(ln) < hi]
        errs = [ln for ln in reqs if "status=503" in ln]
        return len(reqs) / (hi - lo), len(errs) / len(reqs)

    base_rate, base_err = gateway_stats(20, 40)
    spike_rate, spike_err = gateway_stats(ms.SPIKE_START_MIN, ms.SPIKE_END_MIN)
    assert spike_rate > 3 * base_rate
    assert spike_err == base_err == 0
