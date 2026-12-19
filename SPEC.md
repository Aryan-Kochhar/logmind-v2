# LogMind v2 — SPEC

LogMind v1 lets you **ask** questions about logs (RAG chat). v2 also **watches** them: it reads historical logs, detects abnormal behaviour, connects related problems across services, predicts failures before they happen and recommends what to do, with evidence for every claim.

Requirements come from the Bosch LogPulse brief (slides in `docs/brief/`, kept out of git). This is a personal rebuild: written from scratch, no team-repo code copied.

**Judge moment:** on the synthetic dataset, live and offline, the dashboard **ignores the harmless traffic spike**, flags the injected failure **before it happens**, names the **correct root-cause service**, and explains it in plain English. Every number shown is computed from the run.

## 1. Decisions (2026-12-11)

| Topic | Decision |
|---|---|
| Location | `C:\Programming\Projects\LogMind-v2`, repo `github.com/Aryan-Kochhar/logmind-v2`. v1 stays untouched until v2 replaces it on the résumé. |
| Vector store | **Local first** (numpy/FAISS index on disk) so it runs offline; MongoDB Atlas optional behind the same interface. |
| LLM | Ollama local via litellm (as v1). Every call: timeout + deterministic template fallback, so it works with the LLM off. |
| Datasets | Synthetic multi-service (primary demo) · Loghub HDFS + OpenStack (real, labelled) · Apache (v1's format and samples). |
| UI | Streamlit. CLI kept for scripts. |
| Hosting | **Hugging Face Spaces (Docker, free CPU)**, decided 2026-12-11. Hosted **demo mode**: synthetic + 2k samples run live; full HDFS shown from pre-computed results; LLM = Groq (key in Space secrets) → template fallback, since Ollama can't run there; local vector index built at startup. Full offline version (Ollama) runs locally. |
| Agents | 5: Parser, Detector, Correlator, Predictor are deterministic Python; the Advisor is a tool-calling LLM agent. Typed input/output (Pydantic). "Code detects, the LLM explains." |
| Orchestrator | **LangGraph** (decided 2026-12-11; new to me, learning it here). A `StateGraph` with one node per agent and shared state; the Advisor uses LangGraph's tool-calling loop. |

## 2. What it must do (from the slides)

**Day 1 — "the system's eyes"**
1. **Ingest & explore:** load the logs; profile time range, services, levels, line counts.
2. **Parse & structure:** clean lines, extract timestamp (UTC), service, level, message, ids; group messages into templates; save as Parquet.
3. **Key events & metrics:** per service per window: log volume, error rate, latency, CPU/memory when present.
4. **Detect early anomalies:** threshold/statistical detection; error spikes, latency and resource rises; every alert with evidence (window, service, value vs baseline, 3–5 real log lines).
5. **Summarize:** top anomalies, affected services, early signals.

**Day 2 — "the brain & advisor"**
1. **Correlate:** link related anomalies across services and time into incidents; event timeline; likely root cause.
2. **Predict:** risk patterns (error spike, resource saturation, rising latency) → risk High/Medium/Low + estimated time to failure.
3. **Recommend:** remediation per predicted issue (restart, scale up, clear queue) with confidence and expected impact.
4. **Advisor agent:** natural-language questions ("Why is CPU high?", "What should I do?") answered from evidence. This is v1's RAG chat, upgraded.
5. **End-to-end demo:** one dashboard showing events, anomalies, incidents, risk and actions.

**Deliverables:** working prototype (web or Docker), 3–5 agents, dashboard, prediction with explanation (why & what next), ≤ 5-min presentation.
**Stretch:** evidence graph for root cause, time-to-failure forecast, NL query, service health tiles, agent framework.

## 3. Agents

| # | Agent | Input | Output |
|---|---|---|---|
| 1 | Parser | raw logs (+ metrics CSV) | `events.parquet`, `templates.parquet`, `metrics.parquet` |
| 2 | Detector | metrics per window | `anomalies.json` (with evidence) |
| 3 | Correlator | anomalies + shared ids | `incidents.json` (root cause, timeline, graph) |
| 4 | Predictor | metric trends | `risk.json` (level, time to failure, confidence) |
| 5 | Advisor | incident + risk + evidence; user questions | `report.md`, chat answers |

## 4. Principles
- **Code detects, the LLM explains.** Detection, correlation and prediction are deterministic Python; the LLM only words the explanation and never invents numbers.
- **Evidence first.** No alert, incident or prediction without the numbers and real log lines behind it.
- **Normal vs real.** A short burst with stable error rate and latency is labelled a harmless spike, not an anomaly.
- **Look only backwards.** Baselines use past windows only, so "predicted before" is honest.
- **Offline and never crashes.** Local LLM and vector index; every external call has a timeout and a fallback.
- **Real numbers only.** Latency (ms) and metrics measured on real runs; nothing hardcoded.

## 5. Evaluation
| What | Metric | Data |
|---|---|---|
| Detection | precision, recall, F1, false-alarm rate | HDFS (per block, held-out half); synthetic |
| Normal vs real | harmless spike not alerted | synthetic |
| Root cause | correct service ranked #1 | synthetic |
| Prediction | lead time before failure | synthetic |
| System | ms per agent | all |

The synthetic generator writes `ground_truth.json` (failure onset and time, root-cause service, benign spike window) so these are checked automatically.

## 6. Build order — options (pick one)
- **A. Day-1 slice first (recommended).** Parser → metrics → detector → dashboard, working end to end on the synthetic data, then add correlator, predictor, advisor. Mirrors the two slides; always demoable.
- **B. Synthetic-data first.** Build the generator and ground truth before anything else, then each agent is "done" when it passes its ground-truth check. Most rigorous; nothing visible for the first step.
- **C. Advisor first.** Port v1's RAG chat into the new structure, then add the agents behind it. Fastest "wow", but the chat has little evidence to cite until detection exists.

Suggested milestones (if A): **M1** synthetic generator + parser + metrics → **M2** detector with evidence + Day-1 dashboard → **M3** correlator + incidents view → **M4** predictor + risk view → **M5** advisor (RAG + report, with fallback) → **M6** Docker, deploy to Hugging Face Spaces (demo mode), README with live link, architecture diagram and results table, demo video.

## 7. Out of scope
Live production systems, streaming (Kafka), Kubernetes, Grafana/Dynatrace, user accounts, paid services.
