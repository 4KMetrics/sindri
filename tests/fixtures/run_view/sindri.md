---
{
  "goal": {
    "metric_name": "bundle_bytes",
    "direction": "reduce",
    "target_pct": 15.0
  },
  "baseline": {
    "value": 1240000.0,
    "noise_floor": 1200.0,
    "samples": [1241000.0, 1239500.0, 1239500.0]
  },
  "pool": [
    {"id": 1, "name": "Replace moment with date-fns", "expected_impact_pct": -8.0, "status": "kept", "files": ["src/dates.ts"], "notes": null},
    {"id": 2, "name": "Inline the icon sprite", "expected_impact_pct": -3.0, "status": "reverted", "files": [], "notes": null},
    {"id": 3, "name": "Drop the lodash import", "expected_impact_pct": -4.0, "status": "check_failed", "files": [], "notes": null},
    {"id": 4, "name": "Lazy-load the settings route", "expected_impact_pct": -5.0, "status": "pending", "files": [], "notes": null},
    {"id": 5, "name": "Tree-shake the charts package", "expected_impact_pct": -6.0, "status": "pending", "files": [], "notes": null}
  ],
  "branch": "sindri/reduce-bundle-bytes-15pct",
  "started_at": "2026-12-11T18:00:00Z",
  "guardrails": {
    "mode": "local",
    "max_experiments": 50,
    "max_wall_clock_seconds": null,
    "max_reverts_in_a_row": 7,
    "baseline_reps": 3,
    "timeout_per_experiment_seconds": null,
    "reps_policy": null
  },
  "mode": "local",
  "current_best": 1131500.0,
  "run_id": "r-fixture"
}
---

# fixture: a run caught mid-flight (candidate 4 in progress)
