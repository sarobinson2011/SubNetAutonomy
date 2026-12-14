#!/usr/bin/env python3
"""Engineering replay of the frozen SubNetAutonomy evidence. Standard library only."""

import hashlib
import json
import re
import sys
from functools import cache
from pathlib import Path

PROBLEM = "526d757b9e1f40311ba30d1b19da886ee79475b743de2704e3de46b102fa466c"
BUDGETS = (2, 3, 4)
SCENARIOS = ("cost-80", "cost-120", "margin-0", "margin-4ms")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def decode(data):
    obj = json.loads(data.decode("utf-8"))
    # An exact round trip also detects duplicate keys and missing or extra LFs.
    require(encode(obj) == data, "noncanonical JSON")
    return obj


def fields(obj, names):
    require(type(obj) is dict and obj.keys() == set(names.split()), f"expected fields {names}")


def positive(*items):
    require(all(type(x) is int and x > 0 for x in items), "expected positive integer")


def check_tree(root, ids, checkpoint, output):
    def directory(path, names):
        require(not path.is_symlink() and path.is_dir(), f"invalid directory {path}")
        require({p.name for p in path.iterdir()} == set(names), f"unexpected inventory in {path}")

    directory(root, ["run.json", "predictions.json", *ids])
    for name in ids:
        directory(root / name, ["baseline.jsonl", "holdout.jsonl"])
    for path in (root / "run.json", root / "predictions.json", checkpoint,
                 *(root / w / f for w in ids for f in ("baseline.jsonl", "holdout.jsonl"))):
        require(not path.is_symlink() and path.is_file(), f"invalid file {path}")
    for path in (checkpoint, output):
        require(not path.resolve().is_relative_to(root.resolve()), f"must be outside raw: {path}")
    require(not output.is_symlink() and not output.exists(), "output must be fresh")


def check_run(data, run_id, ids):
    run = decode(data)
    fields(run, "schema problem_sha256 run_id controller_pid startup_release_ns "
                "predictions_flushed_ns holdout_release_ns worlds")
    require(run["schema"] == "subnetautonomy-run/1" and run["problem_sha256"] == PROBLEM
            and run["run_id"] == run_id, "run identity")
    start = run["startup_release_ns"]
    flush = run["predictions_flushed_ns"]
    release = run["holdout_release_ns"]
    positive(run["controller_pid"], start, flush, release)
    pids = {run["controller_pid"]}
    rows = run["worlds"]
    require(type(rows) is list and len(rows) == len(ids), "world count")
    for row, wid in zip(rows, ids):
        fields(row, "id pid ppid started_ns ready_ns baseline_started_ns baseline_done_ns "
                    "holdout_started_ns holdout_done_ns ended_ns exitcode")
        positive(row["pid"], row["ppid"])
        require(row["id"] == wid and row["pid"] not in pids
                and row["ppid"] == run["controller_pid"]
                and type(row["exitcode"]) is int and row["exitcode"] == 0, f"{wid} process")
        pids.add(row["pid"])
        times = [row["started_ns"], row["ready_ns"], start, row["baseline_started_ns"],
                 row["baseline_done_ns"], flush, release, row["holdout_started_ns"],
                 row["holdout_done_ns"], row["ended_ns"]]
        positive(*times)
        require(times == sorted(times), f"{wid} phase order")
    for phase in ("baseline", "holdout"):
        require(max(w[phase + "_started_ns"] for w in rows)
                < min(w[phase + "_done_ns"] for w in rows), f"{phase} lacks common overlap")
    return rows


@cache
def expected_digest(job_id):
    return hashlib.pbkdf2_hmac("sha256", str(job_id).encode("ascii"),
                               b"subnetcalibration-v1", 6000, dklen=32).hex()


def trials(data, plan, times, phase, schedule):
    """Validate complete records, in order, between the child's phase timestamps."""
    lines = data.split(b"\n")
    require(len(lines) == len(schedule) + 1 and not lines[-1], f"{phase} line count")
    last = times[phase + "_started_ns"]
    for line, (name, budget, repeat, count) in zip(lines, schedule):
        t = decode(line + b"\n")
        fields(t, "id budget repeat pause_begin_ns enqueued_ns resume_ns jobs")
        require(t["id"] == name and type(t["budget"]) is int and t["budget"] == budget
                and type(t["repeat"]) is int and t["repeat"] == repeat, f"{name} schedule")
        pause, enqueue, resume = t["pause_begin_ns"], t["enqueued_ns"], t["resume_ns"]
        positive(enqueue, resume)
        if phase == "baseline":
            require(pause is None and last <= enqueue <= resume, f"{name} baseline timing")
        else:
            positive(pause)
            require(last <= pause <= enqueue < pause + plan["interruption_ns"] <= resume,
                    f"{name} gate timing")
        jobs = t["jobs"]
        require(type(jobs) is list and len(jobs) == count, f"{name} job count")
        earliest = resume
        for i, job in enumerate(jobs, 1):
            fields(job, "job_id start_ns finish_ns digest")
            require(type(job["job_id"]) is int and job["job_id"] == i
                    and job["digest"] == expected_digest(i), f"{name} job identity or digest {i}")
            start, last = job["start_ns"], job["finish_ns"]
            positive(start, last)
            require(earliest <= start < last, f"{name} job timing {i}")
            earliest = last + (plan["batch_pause_ns"] if i % budget == 0 else 0)
        require(last <= times[phase + "_done_ns"], f"{name} phase overrun")
        yield t


def lower_median(values):
    return sorted(values)[(len(values) - 1) // 2]


def calibration(data, plan, times):
    schedule = [(f"B{b}", b, 0, plan["baseline_batches"] * b) for b in BUDGETS]
    rows = []
    for t in trials(data, plan, times, "baseline", schedule):
        b, jobs = t["budget"], t["jobs"]
        starts = [job["start_ns"] for job in jobs[::b]]
        ends = [job["finish_ns"] for job in jobs[b - 1::b]]
        service = [end - start for start, end in zip(starts, ends)]
        ticks = [right - left for left, right in zip(ends, ends[1:])]
        rows.append(dict(budget=b, service_ns=lower_median(service), tick_ns=lower_median(ticks)))
    return rows


def observations(data, plan, times, world):
    schedule = []
    for i, case in enumerate(world["cases"]):
        for r in range(plan["repeats"]):
            offset = (i + r) % len(BUDGETS)
            for b in BUDGETS[offset:] + BUDGETS[:offset]:
                schedule.append((case["id"], b, r + 1, case["jobs"]))
    by_case = {c["id"]: [{} for _ in range(plan["repeats"])] for c in world["cases"]}
    for t in trials(data, plan, times, "holdout", schedule):
        duration = t["jobs"][-1]["finish_ns"] - t["resume_ns"]
        by_case[t["id"]][t["repeat"] - 1][t["budget"]] = duration
    return [[[repeat[b] for b in BUDGETS] for repeat in group] for group in by_case.values()]


def charged(values, costs):
    return [v + c for v, c in zip(values, costs)]


def leads(objectives):
    return [min(objectives[:i] + objectives[i + 1:]) - value
            for i, value in enumerate(objectives)]


def decision(advantages, margin):
    return next((b for b, lead in zip(BUDGETS, advantages) if lead > margin), "ABSTAIN")


def recommend(vectors):
    worst = [max(column) for column in zip(*vectors)]
    return dict(budget=BUDGETS[worst.index(min(worst))], max_regret_ns=worst)


def minimax(objectives):
    return recommend([[x - min(row) for x in row] for row in objectives])


def forecast(world, baseline, digest, margin):
    cases, objectives = [], []
    for spec in world["cases"]:
        recovery = [row["service_ns"] + (spec["jobs"] // row["budget"] - 1) * row["tick_ns"]
                    for row in baseline]
        costs = charged(recovery, world["charges_ns"])
        cases.append(dict(id=spec["id"], recovery_ns=recovery, winner=decision(leads(costs), margin)))
        objectives.append(costs)
    return dict(id=world["id"], baseline_sha256=digest, baseline=baseline,
                cases=cases, recommendation=minimax(objectives))


def predictions(plan, run_id, root, timings):
    worlds = []
    for w, times in zip(plan["worlds"], timings):
        data = (root / w["id"] / "baseline.jsonl").read_bytes()
        baseline = calibration(data, plan, times)
        worlds.append(forecast(w, baseline, sha(data), plan["tie_margin_ns"]))
    require(len({w["baseline_sha256"] for w in worlds}) == len(worlds), "reused baseline")
    # Taking maxima over the per-world maxima covers all cases for each strategy.
    parent = recommend([w["recommendation"]["max_regret_ns"] for w in worlds])
    return dict(schema="subnetautonomy-predictions/1", run_id=run_id,
                problem_sha256=PROBLEM, worlds=worlds, parent=parent)


def score_case(prediction, repeats, charges, margin):
    pred = prediction["recovery_ns"]
    obs = [lower_median(column) for column in zip(*repeats)]
    advantages = [leads(charged(row, charges)) for row in repeats]
    intervals = [[min(column), max(column)] for column in zip(*advantages)]
    return dict(id=prediction["id"], predicted_ns=pred, observed_ns=obs,
                within=[5 * abs(p - o) <= o for p, o in zip(pred, obs)],
                predicted=decision(leads(charged(pred, charges)), margin),
                observed=decision([low for low, _ in intervals], margin), lead_ns=intervals)


def summary(cases):
    size = len(cases)
    pred = sum(c["predicted"] != "ABSTAIN" for c in cases)
    wins = [sum(c["observed"] == b for c in cases) for b in BUDGETS]
    within = [sum(column) for column in zip(*(c["within"] for c in cases))]
    hits = sum(c["observed"] != "ABSTAIN" and c["observed"] == c["predicted"] for c in cases)
    return dict(cases=size, within=within, predicted_decisive=pred,
                predicted_abstentions=size - pred, observed_decisive=sum(wins),
                observed_abstentions=size - sum(wins), observed_wins=wins, correct=hits)


def evaluate(plan, frozen, records, scenario=None):
    margin = {"margin-0": 0, "margin-4ms": 4_000_000}.get(scenario, plan["tie_margin_ns"])
    scale = {"cost-80": 4, "cost-120": 6}.get(scenario, 5)
    worlds = []
    for spec, prediction, holdout in zip(plan["worlds"], frozen["worlds"], records):
        charges = [c * scale // 5 for c in spec["charges_ns"]]
        cases = [score_case(p, repeats, charges, margin)
                 for p, repeats in zip(prediction["cases"], holdout)]
        worlds.append(dict(id=spec["id"], cases=cases, summary=summary(cases),
                           predicted=minimax([charged(c["predicted_ns"], charges) for c in cases]),
                           observed=minimax([charged(c["observed_ns"], charges) for c in cases])))
    parent = dict(summary=summary([c for w in worlds for c in w["cases"]]),
                  predicted=recommend([w["predicted"]["max_regret_ns"] for w in worlds]),
                  observed=recommend([w["observed"]["max_regret_ns"] for w in worlds]))
    return parent, worlds


def sensitivity(plan, frozen, records, scenario):
    def compact(scope):
        result = {k: scope["summary"][k] for k in ("predicted_decisive", "observed_decisive", "correct")}
        result.update(predicted_budget=scope["predicted"]["budget"],
                      observed_budget=scope["observed"]["budget"])
        return result

    parent, worlds = evaluate(plan, frozen, records, scenario)
    return dict(id=scenario, parent=compact(parent), worlds=[dict(id=w["id"], **compact(w)) for w in worlds])


def federation(frozen, worlds, margin):
    uniform = frozen["parent"]["budget"]
    rows = []
    for pre, post in zip(frozen["worlds"], worlds):
        delegated = pre["recommendation"]["budget"]
        regrets = post["observed"]["max_regret_ns"]
        rows.append(dict(id=pre["id"], delegated_budget=delegated,
                         uniform_max_regret_ns=regrets[BUDGETS.index(uniform)],
                         delegated_max_regret_ns=regrets[BUDGETS.index(delegated)]))
    u = max(w["uniform_max_regret_ns"] for w in rows)
    d = max(w["delegated_max_regret_ns"] for w in rows)
    safe = all(w["delegated_max_regret_ns"] <= w["uniform_max_regret_ns"] for w in rows)
    return {"uniform_budget": uniform, "uniform_max_regret_ns": u, "delegated_max_regret_ns": d,
            "improvement_ns": u - d, "worlds": rows, "pass": safe and u - d > margin}


def gates(parent, worlds):
    p = parent["summary"]
    return dict(within_tolerance=min(p["within"]) >= 20,
                decisive_coverage=p["observed_decisive"] >= 18
                and all(w["summary"]["observed_decisive"] >= 4 for w in worlds),
                strategy_coverage=min(p["observed_wins"]) >= 4,
                winner_accuracy=10 * p["correct"] >= 9 * p["observed_decisive"],
                recommendations=all(s["predicted"]["budget"] == s["observed"]["budget"]
                                    for s in [parent, *worlds]))


def score(problem, run_id, root, checkpoint, output):
    require(re.fullmatch(r"sna-[0-9a-f]{14}", run_id), "invalid run ID")
    raw_problem = problem.read_bytes()
    require(sha(raw_problem) == PROBLEM, "problem digest")
    plan = decode(raw_problem)
    ids = [w["id"] for w in plan["worlds"]]
    check_tree(root, ids, checkpoint, output)
    run = (root / "run.json").read_bytes()
    timings = check_run(run, run_id, ids)
    pre = (root / "predictions.json").read_bytes()
    line = checkpoint.read_bytes()
    require(line == f"PREDICTIONS_SHA256 {sha(pre)}\n".encode("ascii"), "checkpoint mismatch")
    frozen = predictions(plan, run_id, root, timings)
    require(encode(frozen) == pre, "prediction reconstruction mismatch")

    source = dict(problem_sha256=PROBLEM, run_sha256=sha(run), predictions_sha256=sha(pre),
                  checkpoint_sha256=sha(line), worlds=[])
    records = []
    for spec, times, prediction in zip(plan["worlds"], timings, frozen["worlds"]):
        data = (root / spec["id"] / "holdout.jsonl").read_bytes()
        records.append(observations(data, plan, times, spec))
        source["worlds"].append(dict(id=spec["id"], baseline_sha256=prediction["baseline_sha256"],
                                     holdout_sha256=sha(data)))
    parent, worlds = evaluate(plan, frozen, records)
    checks = gates(parent, worlds)
    return dict(schema="subnetautonomy-score/1", run_id=run_id, source=source, parent=parent,
                worlds=worlds, checks=checks, empirical_pass=all(checks.values()),
                sensitivity=[sensitivity(plan, frozen, records, s) for s in SCENARIOS],
                federation=federation(frozen, worlds, plan["tie_margin_ns"]))


def main(args):
    if len(args) != 5:
        sys.exit("usage: score.py problem.json RUN_ID RAW_DIR CHECKPOINT_FILE FRESH_SCORE_FILE")
    problem, run_id, raw, line, target = args
    output = Path(target)
    try:
        result = encode(score(Path(problem), run_id, Path(raw), Path(line), output))
        with output.open("xb") as stream:
            try:
                stream.write(result)
                stream.flush()
            except OSError:
                output.unlink()
                raise
    except (OSError, ValueError, RecursionError, OverflowError, RuntimeError) as error:
        sys.exit(f"score rejected: {error}")


if __name__ == "__main__":
    main(sys.argv[1:])
