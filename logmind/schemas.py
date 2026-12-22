"""Typed records that agents hand to each other."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

Level = Literal["DEBUG", "INFO", "WARN", "ERROR", "FATAL", "UNKNOWN"]
LEVELS: tuple[str, ...] = ("DEBUG", "INFO", "WARN", "ERROR", "FATAL", "UNKNOWN")
ERROR_LEVELS = {"ERROR", "FATAL"}


class Event(BaseModel):
    """One parsed log line. Stored as a row of events.parquet."""

    line_no: int
    timestamp: datetime  # always UTC
    ts_raw: str  # timestamp exactly as written in the log
    service: str
    level: Level
    message: str
    template_id: str
    entity: str | None = None  # trace id, block id or instance id that links lines
    latency_ms: float | None = None
    cpu: float | None = None
    mem: float | None = None
    status: int | None = None


class ParseSummary(BaseModel):
    """What the Parser agent did. Saved as parse_summary.json."""

    dataset: str
    log_format: str
    files: list[str]
    lines_total: int
    lines_parsed: int
    lines_failed: int
    templates: int
    services: list[str]
    start: datetime | None
    end: datetime | None
    elapsed_ms: float


class WindowMetric(BaseModel):
    """Health numbers for one service in one time window. A row of metrics.parquet."""

    service: str
    window_start: datetime
    events: int
    errors: int
    warns: int
    error_rate: float
    templates: int
    latency_p95_ms: float | None = None
    cpu_mean: float | None = None
    mem_mean: float | None = None
