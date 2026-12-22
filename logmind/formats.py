"""Line formats for each supported log source, and where each dataset lives."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class LogFormat:
    name: str
    line_re: str  # named groups: ts, level, msg, and service if the line has one
    ts_format: str  # strptime format of the ts group
    service: str | None = None  # fixed service name when the line has none
    entity_re: str | None = None  # one group: id that links related lines
    fields: dict[str, str] = field(default_factory=dict)  # column -> regex with one group
    latency_scale: float = 1.0  # multiply latency to get milliseconds


FORMATS = {
    "synthetic": LogFormat(
        name="synthetic",
        line_re=r"^(?P<ts>\S+) (?P<level>[A-Z]+) (?P<service>\w+) (?P<msg>.*)$",
        ts_format="%Y-%m-%dT%H:%M:%S.%fZ",
        entity_re=r"trace=([0-9a-f]+)",
        fields={
            "latency_ms": r"latency_ms=(\d+)",
            "cpu": r"cpu=([\d.]+)",
            "mem": r"mem=([\d.]+)",
            "status": r"status=(\d+)",
        },
    ),
    "hdfs": LogFormat(
        name="hdfs",
        line_re=r"^(?P<ts>\d{6} \d{6}) \d+ (?P<level>[A-Z]+) (?P<service>[\w.$]+): (?P<msg>.*)$",
        ts_format="%y%m%d %H%M%S",
        entity_re=r"(blk_-?\d+)",
    ),
    "openstack": LogFormat(
        name="openstack",
        line_re=(
            r"^(?P<service>[a-z-]+)\.log\S* "
            r"(?P<ts>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+) \d+ "
            r"(?P<level>[A-Z]+) \S+ ?(?P<msg>.*)$"
        ),
        ts_format="%Y-%m-%d %H:%M:%S.%f",
        entity_re=r"\[instance: ([0-9a-f-]{36})\]",
        fields={"latency_ms": r"time: ([\d.]+)", "status": r"status: (\d+)"},
        latency_scale=1000.0,
    ),
    "apache": LogFormat(
        name="apache",
        line_re=(
            r"^\[(?P<ts>\w{3} \w{3} \d{2} \d{2}:\d{2}:\d{2} \d{4})\] "
            r"\[(?P<level>\w+)\] (?P<msg>.*)$"
        ),
        ts_format="%a %b %d %H:%M:%S %Y",
        service="apache",
    ),
}

RAW = Path("data/raw")

# dataset name -> (format name, files)
DATASETS: dict[str, tuple[str, list[Path]]] = {
    "synthetic": ("synthetic", [Path("data/synthetic/synthetic.log")]),
    "hdfs_2k": ("hdfs", [RAW / "samples/HDFS_2k.log"]),
    "hdfs": ("hdfs", [RAW / "hdfs/HDFS.log"]),
    "openstack_2k": ("openstack", [RAW / "samples/OpenStack_2k.log"]),
    "openstack": (
        "openstack",
        [
            RAW / "openstack/openstack_normal1.log",
            RAW / "openstack/openstack_normal2.log",
            RAW / "openstack/openstack_abnormal.log",
        ],
    ),
    "apache_2k": ("apache", [RAW / "samples/Apache_2k.log"]),
    "apache": ("apache", [RAW / "apache/Apache.log"]),
}
