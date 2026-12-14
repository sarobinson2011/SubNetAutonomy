#!/usr/bin/env python3
"""Run the four frozen Autonomy worlds in the prepared Ubuntu namespace."""

import hashlib
import json
import multiprocessing as mp
from multiprocessing.connection import wait
import os
from pathlib import Path
import re
import sys
from time import monotonic, monotonic_ns
from types import ModuleType


PROBLEM = "526d757b9e1f40311ba30d1b19da886ee79475b743de2704e3de46b102fa466c"
SETUP_TIMEOUT = 90
HOLDOUT_TIMEOUT = 350


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_capture(plan):
    # Load only the verified source beside this script, even under -IB.
    path = Path(__file__).resolve().with_name("guest.py")
    source = path.read_bytes()
    if sha(source) != plan["capture_sha256"]:
        raise ValueError("capture module digest mismatch")
    module = ModuleType("calibration_capture")
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module.capture


def write_json(path, data):
    payload = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with path.open("xb") as output:
        output.write(payload)


def lower_median(values):
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 2]


def estimate(record):
    b, jobs = record["budget"], record["jobs"]
    finishes = [j["finish_ns"] for j in jobs[b - 1::b]]
    service = lower_median(t - j["start_ns"] for t, j in zip(finishes, jobs[::b]))
    tick = lower_median(v - u for u, v in zip(finishes, finishes[1:]))
    return dict(budget=b, service_ns=service, tick_ns=tick)


def recommend(budgets, costs):
    regrets = [max(row[i] - min(row) for row in costs) for i in range(len(budgets))]
    return dict(budget=budgets[regrets.index(min(regrets))], max_regret_ns=regrets)


def predict(plan, run_id, raw):
    budgets = plan["budgets"]
    worlds, all_costs = [], []
    for spec in plan["worlds"]:
        data = (raw / spec["id"] / "baseline.jsonl").read_bytes()
        baseline = [estimate(json.loads(line)) for line in data.splitlines()]
        if [r["budget"] for r in baseline] != budgets:
            raise ValueError("missing or unordered baselines")
        cases, costs = [], []
        for case in spec["cases"]:
            recovery = [r["service_ns"] + (case["jobs"] // r["budget"] - 1) * r["tick_ns"]
                        for r in baseline]
            charged = [r + c for r, c in zip(recovery, spec["charges_ns"])]
            first, second, _ = sorted(charged)
            winner = (budgets[charged.index(first)]
                      if second - first > plan["tie_margin_ns"] else "ABSTAIN")
            cases.append(dict(id=case["id"], recovery_ns=recovery, winner=winner))
            costs.append(charged)
        all_costs.extend(costs)
        worlds.append(dict(id=spec["id"], baseline_sha256=sha(data), baseline=baseline,
                           cases=cases, recommendation=recommend(budgets, costs)))
    return dict(schema="subnetautonomy-predictions/1", problem_sha256=PROBLEM,
                run_id=run_id, worlds=worlds, parent=recommend(budgets, all_costs))


def world(plan, spec, folder, capture, report, startup, holdout, aborted):
    started = monotonic_ns()
    folder.mkdir()
    budgets = plan["budgets"]

    def trial(output, name, budget, repeat, jobs):
        if aborted.is_set():
            raise RuntimeError("controller aborted")
        output.write(capture(plan, name, budget, repeat, jobs))
        output.flush()

    with report:
        report.send(("ready", dict(started_ns=started, pid=os.getpid(),
                                   ppid=os.getppid(), ready_ns=monotonic_ns())))
        if not startup.wait(SETUP_TIMEOUT) or aborted.is_set():
            raise RuntimeError("startup barrier failed")
        with (folder / "baseline.jsonl").open("xb") as output:
            begin = monotonic_ns()
            for budget in budgets:
                trial(output, f"B{budget}", budget, 0, budget * plan["baseline_batches"])
        end = monotonic_ns()
        report.send(("baseline", dict(baseline_started_ns=begin, baseline_done_ns=end)))

        if not holdout.wait(SETUP_TIMEOUT) or aborted.is_set():
            raise RuntimeError("prediction barrier failed")
        with (folder / "holdout.jsonl").open("xb") as output:
            begin = monotonic_ns()
            for i, case in enumerate(spec["cases"], 1):
                for repeat in range(1, plan["repeats"] + 1):
                    shift = (i + repeat - 2) % len(budgets)
                    for budget in budgets[shift:] + budgets[:shift]:
                        trial(output, case["id"], budget, repeat, case["jobs"])
        end = monotonic_ns()
        report.send(("finished", dict(holdout_started_ns=begin, holdout_done_ns=end,
                                      ended_ns=monotonic_ns())))


def collect(children, phase, timeout):
    deadline = monotonic() + timeout
    pending = {reader: (proc, row) for proc, reader, row in children}
    while pending:
        ready = wait(pending, max(0, deadline - monotonic()))
        if not ready:
            raise TimeoutError(f"timeout waiting for {phase}")
        for reader in ready:
            proc, row = pending.pop(reader)
            try:
                received, fields = reader.recv()
            except EOFError as exc:
                raise RuntimeError(f"{row['id']} exited before {phase}") from exc
            if received != phase:
                raise RuntimeError(f"unexpected phase from {row['id']}")
            row.update(fields)
            if row["pid"] != proc.pid or row["ppid"] != os.getpid():
                raise RuntimeError("unexpected child identity")


def join(children, timeout):
    deadline = monotonic() + timeout
    for proc, _, row in children:
        proc.join(max(0, deadline - monotonic()))
        row["exitcode"] = proc.exitcode


def run(plan, run_id, raw, capture):
    ctx = mp.get_context("fork")
    startup, holdout, aborted = ctx.Event(), ctx.Event(), ctx.Event()
    children = []
    receipt = dict(schema="subnetautonomy-run/1", problem_sha256=PROBLEM,
                   run_id=run_id, controller_pid=os.getpid(), worlds=[])
    try:
        for spec in plan["worlds"]:
            row = dict(id=spec["id"])
            reader, writer = ctx.Pipe(duplex=False)
            proc = ctx.Process(name=spec["id"], target=world,
                               args=(plan, spec, raw / spec["id"], capture, writer,
                                     startup, holdout, aborted))
            proc.start()
            writer.close()
            children.append((proc, reader, row))
            receipt["worlds"].append(row)

        collect(children, "ready", SETUP_TIMEOUT)
        receipt["startup_release_ns"] = monotonic_ns()
        startup.set()
        collect(children, "baseline", SETUP_TIMEOUT)
        checkpoint = raw / "predictions.json"
        write_json(checkpoint, predict(plan, run_id, raw))
        print("PREDICTIONS_SHA256", sha(checkpoint.read_bytes()), flush=True)
        receipt["predictions_flushed_ns"] = monotonic_ns()
        receipt["holdout_release_ns"] = monotonic_ns()
        holdout.set()
        collect(children, "finished", HOLDOUT_TIMEOUT)
        join(children, 10)
        if any(row["exitcode"] != 0 for row in receipt["worlds"]):
            raise RuntimeError("world failed to exit cleanly")
        write_json(raw / "run.json", receipt)
    except BaseException:
        # Give an active HTTP trial time to finish and reap its own service.
        aborted.set()
        startup.set()
        holdout.set()
        join(children, 35)
        for proc, _, _ in children:
            if proc.is_alive():
                proc.kill()
        join(children, 5)
        print("Incomplete run", json.dumps(receipt, sort_keys=True), file=sys.stderr)
        raise
    finally:
        for proc, reader, _ in children:
            reader.close()
            if not proc.is_alive():
                proc.close()


def main(problem, run_id, raw):
    data = problem.read_bytes()
    if sha(data) != PROBLEM:
        raise ValueError("problem digest mismatch")
    if not re.fullmatch(r"sna-[0-9a-f]{14}", run_id):
        raise ValueError("invalid run ID")
    plan = json.loads(data)
    capture = load_capture(plan)
    raw.mkdir(mode=0o700, parents=True, exist_ok=True)
    if raw.is_symlink() or any(raw.iterdir()):
        raise FileExistsError("use a fresh or empty raw directory")
    run(plan, run_id, raw, capture)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("usage: python3 -IB run.py problem.json RUN_ID RAW_DIR")
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
