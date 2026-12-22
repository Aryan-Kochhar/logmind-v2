"""Parser agent: raw log lines -> structured events and message templates.

Steps for each chunk of lines:
1. A regex for the log format splits each line into timestamp, level, service and message.
2. Timestamps are converted to UTC. The original text is kept in ts_raw.
3. Numbers we care about (latency, cpu, mem, status) and the linking id are pulled out.
4. Changing parts of the message (ids, IPs, numbers) are masked, then Drain3 groups
   the masked messages into templates. Each log level has its own Drain3 miner, so an
   ERROR line is never merged with an INFO line that looks similar.

Outputs in artifacts/<dataset>/: events.parquet, templates.parquet, parse_summary.json.
"""

from __future__ import annotations

import argparse
import time
from collections import Counter
from collections.abc import Iterator
from itertools import islice
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from drain3 import TemplateMiner
from drain3.template_miner_config import TemplateMinerConfig

from logmind.formats import DATASETS, FORMATS, LogFormat
from logmind.schemas import LEVELS, ParseSummary

CHUNK_LINES = 500_000

# Plain strings with no lookarounds, so pandas can run them in pyarrow's fast RE2 engine.
MASKS = [
    (r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<UUID>"),
    (r"blk_-?\d+", "<BLK>"),
    (r"\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?", "<IP>"),
    (r"\b[0-9a-f]{12,}\b", "<HEX>"),
    (r"-?\b\d+(?:\.\d+)?\b", "<NUM>"),
]

EVENT_SCHEMA = pa.schema([
    ("line_no", pa.int64()),
    ("timestamp", pa.timestamp("ms", tz="UTC")),
    ("ts_raw", pa.string()),
    ("service", pa.string()),
    ("level", pa.string()),
    ("message", pa.string()),
    ("template_id", pa.string()),
    ("entity", pa.string()),
    ("latency_ms", pa.float64()),
    ("cpu", pa.float64()),
    ("mem", pa.float64()),
    ("status", pa.int32()),
])


LEVEL_ALIASES = {
    "TRACE": "DEBUG",
    "NOTICE": "INFO",
    "WARNING": "WARN",
    "ERR": "ERROR",
    "CRIT": "FATAL",
    "CRITICAL": "FATAL",
    "ALERT": "FATAL",
    "EMERG": "FATAL",
}


def normalize_level(raw: str) -> str:
    """Map a raw level word from any log format to one of schemas.LEVELS."""
    level = raw.strip().upper()
    level = LEVEL_ALIASES.get(level, level)
    return level if level in LEVELS else "UNKNOWN"


def mask(messages: pd.Series) -> pd.Series:
    for pattern, token in MASKS:
        messages = messages.str.replace(pattern, token, regex=True)
    return messages


def read_chunks(files: list[Path], size: int) -> Iterator[list[str]]:
    for path in files:
        with path.open(encoding="utf-8", errors="replace") as f:
            lines = (ln.rstrip("\r\n") for ln in f)
            while chunk := list(islice(lines, size)):
                yield chunk


class TemplateBook:
    """Drain3 miners, one per level, plus a cache so each distinct message is mined once."""

    def __init__(self) -> None:
        self.miners: dict[str, TemplateMiner] = {}
        self.cache: dict[tuple[str, str], str] = {}
        self.counts: Counter[str] = Counter()
        self.examples: dict[str, str] = {}

    def _miner(self, level: str) -> TemplateMiner:
        if level not in self.miners:
            config = TemplateMinerConfig()
            config.drain_sim_th = 0.4
            config.drain_depth = 4
            config.parametrize_numeric_tokens = True
            config.profiling_enabled = False
            self.miners[level] = TemplateMiner(config=config)
        return self.miners[level]

    def assign(self, levels: pd.Series, masked: pd.Series, raw: pd.Series) -> list[str]:
        ids = []
        for level, text, original in zip(levels, masked, raw, strict=True):
            key = (level, text)
            tid = self.cache.get(key)
            if tid is None:
                cluster = self._miner(level).add_log_message(text)
                tid = f"{level}-{cluster['cluster_id']}"
                self.cache[key] = tid
                self.examples.setdefault(tid, original)
            ids.append(tid)
        self.counts.update(ids)
        return ids

    def table(self) -> pd.DataFrame:
        rows = []
        for level, miner in self.miners.items():
            for cluster in miner.drain.clusters:
                tid = f"{level}-{cluster.cluster_id}"
                rows.append({
                    "template_id": tid,
                    "level": level,
                    "template": cluster.get_template(),
                    "count": self.counts.get(tid, 0),
                    "example": self.examples.get(tid, ""),
                })
        return pd.DataFrame(rows).sort_values("count", ascending=False, ignore_index=True)


def parse_chunk(lines: list[str], first_line_no: int, fmt: LogFormat,
                book: TemplateBook) -> tuple[pd.DataFrame, int]:
    """Parse one chunk. Returns the events and the number of lines that failed."""
    raw = pd.Series(lines, dtype="str")
    parts = raw.str.extract(fmt.line_re)
    ts = pd.to_datetime(parts["ts"], format=fmt.ts_format, utc=True, errors="coerce")
    ok = parts["msg"].notna() & ts.notna()
    parts, ts = parts[ok], ts[ok]
    msg = parts["msg"]

    raw_levels = parts["level"]
    level_map = {v: normalize_level(v) for v in raw_levels.unique()}
    levels = raw_levels.map(level_map)

    df = pd.DataFrame({
        "line_no": parts.index.to_numpy() + first_line_no,
        "timestamp": ts,
        "ts_raw": parts["ts"],
        "service": parts["service"] if "service" in parts else fmt.service,
        "level": levels,
        "message": msg,
    })
    df["template_id"] = book.assign(levels, mask(msg), msg)
    df["entity"] = msg.str.extract(fmt.entity_re)[0] if fmt.entity_re else None
    for col in ("latency_ms", "cpu", "mem", "status"):
        pattern = fmt.fields.get(col)
        df[col] = pd.to_numeric(msg.str.extract(pattern)[0]) if pattern else None
    if fmt.latency_scale != 1.0:
        df["latency_ms"] = df["latency_ms"] * fmt.latency_scale
    df["status"] = df["status"].astype("Int32")
    return df, int((~ok).sum())


def parse_files(fmt_name: str, files: list[Path], out_dir: Path, dataset: str,
                chunk_lines: int = CHUNK_LINES) -> ParseSummary:
    started = time.perf_counter()
    fmt = FORMATS[fmt_name]
    book = TemplateBook()
    out_dir.mkdir(parents=True, exist_ok=True)

    total = parsed = failed = 0
    services: set[str] = set()
    start = end = None
    with pq.ParquetWriter(out_dir / "events.parquet", EVENT_SCHEMA) as writer:
        for chunk in read_chunks(files, chunk_lines):
            df, bad = parse_chunk(chunk, total, fmt, book)
            total += len(chunk)
            failed += bad
            parsed += len(df)
            if df.empty:
                continue
            services.update(df["service"].unique())
            lo, hi = df["timestamp"].min(), df["timestamp"].max()
            start = lo if start is None else min(start, lo)
            end = hi if end is None else max(end, hi)
            writer.write_table(pa.Table.from_pandas(df, schema=EVENT_SCHEMA, preserve_index=False))

    templates = book.table()
    templates.to_parquet(out_dir / "templates.parquet", index=False)

    summary = ParseSummary(
        dataset=dataset,
        log_format=fmt_name,
        files=[str(f) for f in files],
        lines_total=total,
        lines_parsed=parsed,
        lines_failed=failed,
        templates=len(templates),
        services=sorted(services),
        start=start,
        end=end,
        elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    (out_dir / "parse_summary.json").write_text(summary.model_dump_json(indent=2), encoding="utf-8")
    return summary


def parse_dataset(dataset: str, artifacts: Path = Path("artifacts")) -> ParseSummary:
    fmt_name, files = DATASETS[dataset]
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise FileNotFoundError(f"missing log files for {dataset}: {missing}")
    return parse_files(fmt_name, files, artifacts / dataset, dataset)


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse a log dataset into events.parquet")
    parser.add_argument("--dataset", required=True, choices=sorted(DATASETS))
    args = parser.parse_args()
    s = parse_dataset(args.dataset)
    print(f"{s.dataset}: {s.lines_parsed}/{s.lines_total} lines parsed, "
          f"{s.lines_failed} failed, {s.templates} templates, "
          f"{len(s.services)} services, {s.elapsed_ms:.0f} ms")


if __name__ == "__main__":
    main()
