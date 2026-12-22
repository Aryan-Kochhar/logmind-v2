# LogMind v2

Multi-agent log analysis. Reads logs from several services, finds abnormal behaviour with evidence,
groups related alerts into incidents, predicts failures before they happen and explains them in
plain English.

Work in progress. See `SPEC.md` for the plan.

## Setup

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Synthetic data

```powershell
python scripts/make_synthetic.py
```

Writes `data/synthetic/synthetic.log` and `data/synthetic/ground_truth.json`.

## Parse and compute metrics

```powershell
python -m logmind.agents.parser --dataset synthetic
python -m logmind.metrics --dataset synthetic
```

Datasets: `synthetic`, `hdfs_2k`, `hdfs`, `openstack_2k`, `openstack`, `apache_2k`, `apache`.
Loghub files go in `data/raw/` (not committed). Outputs go to `artifacts/<dataset>/`.
