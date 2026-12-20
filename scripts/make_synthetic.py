"""Generate a synthetic multi-service log dataset with a known failure.

Four services call each other in a chain: gateway -> orders -> payments -> db.
The dataset contains two events the agents must tell apart:

* a harmless traffic spike on gateway (volume x5, error rate unchanged)
* a real failure: a memory leak in db that causes timeouts, which spread
  up the chain to payments, orders and gateway

ground_truth.json records what happened and when. The agents never read it;
only the evaluation does.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import UTC, datetime, timedelta
from pathlib import Path

SERVICES = ["gateway", "orders", "payments", "db"]
DEPENDENCIES = [("gateway", "orders"), ("orders", "payments"), ("payments", "db")]

START = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)
DURATION_MIN = 120
BASE_RPS = 2.0
HEARTBEAT_S = 10

SPIKE_START_MIN, SPIKE_END_MIN, SPIKE_MULT = 40, 45, 5.0
LEAK_ONSET_MIN = 70
FAILURE_MIN = 95
BASE_DB_MEM = 55.0
TIMEOUT_MEM = 80.0  # db starts timing out above this memory %

BASE_CPU = {"gateway": 22.0, "orders": 30.0, "payments": 28.0, "db": 35.0}
BASE_MEM = {"gateway": 42.0, "orders": 48.0, "payments": 45.0, "db": BASE_DB_MEM}
BASE_LAT = {"gateway": 8.0, "orders": 20.0, "payments": 35.0, "db": 12.0}

BACKGROUND_WARNS = {
    "gateway": "slow client connection closed",
    "orders": "inventory cache miss",
    "payments": "card declined by issuer",
    "db": "slow query table=orders",
}


def db_mem(minute: float) -> float:
    """Return db memory use in percent at a given minute, before noise is added."""
    if minute < LEAK_ONSET_MIN:
        return BASE_DB_MEM
    t = minute - LEAK_ONSET_MIN
    return min(97.0,BASE_DB_MEM+0.064*t**2)


def iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def line(ts: datetime, level: str, service: str, msg: str) -> str:
    return f"{iso(ts)} {level} {service} {msg}"


def timeout_prob(mem: float) -> float:
    """Chance that one db query times out, given db memory use."""
    if mem <= TIMEOUT_MEM:
        return 0.0
    return min(1.0, (mem - TIMEOUT_MEM) / 15.0) * 0.6


def request_lines(rng: random.Random, ts: datetime, minute: float, in_spike: bool) -> list:
    """Log lines for one request travelling gateway -> orders -> payments -> db."""
    trace = f"{rng.getrandbits(48):012x}"
    mem = db_mem(minute)
    lat_mult = 1.3 if in_spike else 1.0
    db_lat = BASE_LAT["db"] * (1 + max(0.0, mem - 60.0) / 10.0)
    timed_out = rng.random() < timeout_prob(mem)

    def lat(service: str, base: float) -> int:
        return max(1, int(rng.gauss(base * lat_mult, base * 0.25)))

    out = []
    t = ts
    order_id = rng.randint(100000, 999999)
    amount = round(rng.uniform(5, 400), 2)

    if timed_out:
        out.append((t + timedelta(milliseconds=3), "ERROR", "db",
                    f"trace={trace} query timeout after 5000ms table=payments latency_ms=5000"))
        out.append((t + timedelta(milliseconds=2), "ERROR", "payments",
                    f"trace={trace} db call failed order_id={order_id} latency_ms=5012"))
        out.append((t + timedelta(milliseconds=1), "WARN", "orders",
                    f"trace={trace} payment failed order_id={order_id} latency_ms=5030"))
        out.append((t, "ERROR", "gateway",
                    f"trace={trace} POST /api/checkout status=503 latency_ms=5041"))
        return out

    out.append((t + timedelta(milliseconds=3), "INFO", "db",
                f"trace={trace} query ok table=payments rows=1 latency_ms={lat('db', db_lat)}"))
    out.append((t + timedelta(milliseconds=2), "INFO", "payments",
                f"trace={trace} payment authorized order_id={order_id} amount={amount} "
                f"latency_ms={lat('payments', BASE_LAT['payments'])}"))
    out.append((t + timedelta(milliseconds=1), "INFO", "orders",
                f"trace={trace} order created order_id={order_id} "
                f"latency_ms={lat('orders', BASE_LAT['orders'])}"))
    out.append((t, "INFO", "gateway",
                f"trace={trace} POST /api/checkout status=200 "
                f"latency_ms={lat('gateway', BASE_LAT['gateway'])}"))

    # Background noise: rare harmless warnings so the data is not too clean.
    if rng.random() < 0.01:
        svc = rng.choice(SERVICES)
        out.append((t + timedelta(milliseconds=4), "WARN", svc,
                    f"trace={trace} {BACKGROUND_WARNS[svc]}"))
    return out


def heartbeat_lines(rng: random.Random, ts: datetime, minute: float, in_spike: bool) -> list:
    out = []
    for svc in SERVICES:
        cpu = BASE_CPU[svc] + rng.gauss(0, 3)
        mem = BASE_MEM[svc] + rng.gauss(0, 1.5)
        if svc == "gateway" and in_spike:
            cpu += 35
        if svc == "db":
            mem = db_mem(minute) + rng.gauss(0, 1.0)
            cpu += max(0.0, mem - 70.0) * 0.8  # garbage collection pressure
        cpu = min(99.0, max(1.0, cpu))
        mem = min(99.0, max(1.0, mem))
        out.append((ts, "INFO", svc, f"heartbeat cpu={cpu:.1f} mem={mem:.1f}"))
    return out


def generate(out_dir: Path, seed: int = 42) -> tuple[Path, Path]:
    """Write synthetic.log and ground_truth.json to out_dir. Same seed gives same files."""
    rng = random.Random(seed)
    events = []
    for sec in range(DURATION_MIN * 60):
        ts = START + timedelta(seconds=sec)
        minute = sec / 60.0
        in_spike = SPIKE_START_MIN <= minute < SPIKE_END_MIN
        rps = BASE_RPS * (SPIKE_MULT if in_spike else 1.0) * rng.uniform(0.7, 1.3)
        n = int(rps) + (1 if rng.random() < rps - int(rps) else 0)
        for _ in range(n):
            offset = timedelta(milliseconds=rng.randint(0, 995))
            events.extend(request_lines(rng, ts + offset, minute, in_spike))
        if sec % HEARTBEAT_S == 0:
            events.extend(heartbeat_lines(rng, ts, minute, in_spike))

    events.sort(key=lambda e: e[0])  # stable sort keeps generation order for equal times

    out_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "synthetic.log"
    with log_path.open("w", encoding="utf-8", newline="\n") as f:
        for ts, level, svc, msg in events:
            f.write(line(ts, level, svc, msg) + "\n")

    truth = {
        "dataset": "synthetic",
        "seed": seed,
        "start": iso(START),
        "end": iso(START + timedelta(minutes=DURATION_MIN)),
        "services": SERVICES,
        "dependencies": [list(d) for d in DEPENDENCIES],
        "benign_spike": {
            "service": "gateway",
            "start": iso(START + timedelta(minutes=SPIKE_START_MIN)),
            "end": iso(START + timedelta(minutes=SPIKE_END_MIN)),
            "traffic_multiplier": SPIKE_MULT,
        },
        "failure": {
            "type": "memory_leak",
            "root_cause_service": "db",
            "onset": iso(START + timedelta(minutes=LEAK_ONSET_MIN)),
            "failure_time": iso(START + timedelta(minutes=FAILURE_MIN)),
            "affected_services": ["db", "payments", "orders", "gateway"],
        },
        "line_count": len(events),
    }
    truth_path = out_dir / "ground_truth.json"
    truth_path.write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    return log_path, truth_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("data/synthetic"))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    log_path, truth_path = generate(args.out, args.seed)
    print(f"wrote {log_path} and {truth_path}")


if __name__ == "__main__":
    main()
