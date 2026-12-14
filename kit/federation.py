"""A12 offline routing test. The review caller must establish eligible Autonomy
PASS and supply the independently verified, replayed Autonomy score bytes.
This receipt alone cannot establish operator eligibility or release status.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import sys

PROBLEM = "526d757b9e1f40311ba30d1b19da886ee79475b743de2704e3de46b102fa466c"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def require(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    require(path.is_file() and not path.is_symlink(), f"expected regular file {path}")
    return path.read_bytes()


def decode(data):
    obj = json.loads(data)
    require(encode(obj) == data, "noncanonical JSON")
    return obj


class RouteError(ValueError):
    pass


class Router:
    def __init__(self, default, expected, routes):
        self.default = default
        self.routes = {}
        for route in routes:
            name = route["id"]
            if name in self.routes:
                raise RouteError("duplicate world")
            if name not in expected:
                raise RouteError("unknown world")
            if route["bundle_sha256"] != expected[name]["bundle_sha256"]:
                raise RouteError("source mismatch")
            if encode(route) != encode(expected[name]):
                raise RouteError("invalid delegation")
            self.routes[name] = route
        if list(self.routes) != list(expected):
            raise RouteError("missing or unordered world")

    def lookup(self, name, delegate=False):
        if name not in self.routes:
            raise RouteError("unknown world")
        return self.routes[name]["budget"] if delegate else self.default


def rejects(reason, attempt):
    try:
        attempt()
    except RouteError as error:
        return str(error) == reason
    return False


def validate_processes(run):
    children = run["worlds"]
    parent = run["controller_pid"]
    pids = [parent] + [c["pid"] for c in children]
    require(all(type(n) is int and n > 0 for n in pids) and len(set(pids)) == 5, "PID identity")
    for child in children:
        require(type(child["ppid"]) is int and child["ppid"] == parent and
                type(child["exitcode"]) is int and child["exitcode"] == 0, "parent link or exit")
        times = [child["started_ns"], child["ready_ns"], run["startup_release_ns"],
                 child["baseline_started_ns"], child["baseline_done_ns"],
                 run["predictions_flushed_ns"], run["holdout_release_ns"],
                 child["holdout_started_ns"], child["holdout_done_ns"], child["ended_ns"]]
        require(all(type(n) is int and n > 0 for n in times) and times == sorted(times), "runtime order")
    for phase in ("baseline", "holdout"):
        require(max(c[phase + "_started_ns"] for c in children) <
                min(c[phase + "_done_ns"] for c in children), phase + " overlap")


def main(problem, run_id, raw, checkpoint, score_path, output):
    require(not os.path.lexists(output) and not output.resolve().is_relative_to(raw.resolve()),
            "fresh output outside raw required")
    plan_bytes, score_bytes = read(problem), read(score_path)
    require(sha(plan_bytes) == PROBLEM and re.fullmatch("sna-[0-9a-f]{14}", run_id), "problem or run")
    plan, score = decode(plan_bytes), decode(score_bytes)
    predicates = ("within_tolerance", "decisive_coverage", "strategy_coverage", "winner_accuracy", "recommendations")
    require(score["schema"] == "subnetautonomy-score/1" and score["run_id"] == run_id and
            score["empirical_pass"] is True and encode(score["checks"]) == encode(dict.fromkeys(predicates, True)),
            "Autonomy empirical PASS required")
    ids = [w["id"] for w in plan["worlds"]]
    budgets = plan["budgets"]
    require(not raw.is_symlink() and {p.name for p in raw.iterdir()} == set(ids) | {"run.json", "predictions.json"},
            "raw layout")
    rb, pb, cp = read(raw / "run.json"), read(raw / "predictions.json"), read(checkpoint)
    run, predictions = decode(rb), decode(pb)
    require(cp == ("PREDICTIONS_SHA256 " + sha(pb) + "\n").encode(), "checkpoint binding")
    for obj, kind in ((run, "run"), (predictions, "predictions")):
        require(obj["schema"] == f"subnetautonomy-{kind}/1" and obj["problem_sha256"] == PROBLEM
                and obj["run_id"] == run_id, kind + " identity")
    for obj in (run, predictions, score, score["source"]):
        require([w["id"] for w in obj["worlds"]] == ids, "wrong world membership or order")
    validate_processes(run)
    default = predictions["parent"]["budget"]
    require(type(default) is int and default in budgets and
            encode(predictions["parent"]) == encode(score["parent"]["predicted"]), "uniform policy")

    source = dict(problem_sha256=PROBLEM, run_sha256=sha(rb), predictions_sha256=sha(pb),
                  checkpoint_sha256=sha(cp), worlds=[])
    bundles, expected, routes = [], {}, []
    for i, name in enumerate(ids):
        directory = raw / name
        require(not directory.is_symlink() and {p.name for p in directory.iterdir()} ==
                {"baseline.jsonl", "holdout.jsonl"}, "world layout")
        baseline = sha(read(directory / "baseline.jsonl"))
        holdout = sha(read(directory / "holdout.jsonl"))
        src = dict(id=name, baseline_sha256=baseline, holdout_sha256=holdout)
        source["worlds"].append(src)
        frozen = predictions["worlds"][i]
        scored = score["worlds"][i]
        require(frozen["baseline_sha256"] == baseline and
                encode(frozen["recommendation"]) == encode(scored["predicted"]), "frozen world policy")
        budget = frozen["recommendation"]["budget"]
        require(type(budget) is int and budget in budgets, "unknown budget")
        bundle = dict(source=src, process=run["worlds"][i], predictions_sha256=sha(pb), run_sha256=sha(rb))
        bundles.append(bundle)
        expected[name] = dict(id=name, budget=budget, bundle_sha256=sha(encode(bundle)))
        # Build the candidate from the score's own bindings, then compare to raw.
        supplied = dict(bundle, source=score["source"]["worlds"][i],
                        predictions_sha256=score["source"]["predictions_sha256"], run_sha256=score["source"]["run_sha256"])
        routes.append(dict(id=scored["id"], budget=scored["predicted"]["budget"], bundle_sha256=sha(encode(supplied))))
    require(encode(source) == encode(score["source"]), "score source binding")
    require(len({(s["baseline_sha256"], s["holdout_sha256"]) for s in source["worlds"]}) == 4,
            "world evidence reused")
    router = Router(default, expected, routes)
    swapped = [dict(r) for r in routes]
    key = "bundle_sha256"
    swapped[0][key], swapped[1][key] = swapped[1][key], swapped[0][key]
    controls = dict(
        unknown_rejected=rejects("unknown world", lambda: router.lookup("W99", True)),
        duplicate_rejected=rejects("duplicate world", lambda: Router(default, expected, [routes[0], *routes])),
        swapped_rejected=rejects("source mismatch", lambda: Router(default, expected, swapped)),
    )
    lookups, worlds = [], []
    for name, world in zip(ids, score["worlds"]):
        uniform, delegated = router.lookup(name), router.lookup(name, True)
        lookups.append(dict(id=name, uniform=uniform, delegated=delegated,
                            matched=uniform == default and delegated == expected[name]["budget"]))
        regrets = world["observed"]["max_regret_ns"]
        require(len(regrets) == 3 and all(type(x) is int and x >= 0 for x in regrets), "observed regrets")
        worlds.append(dict(id=name, delegated_budget=delegated,
                           uniform_max_regret_ns=regrets[budgets.index(uniform)],
                           delegated_max_regret_ns=regrets[budgets.index(delegated)]))
    uniform_max = max(w["uniform_max_regret_ns"] for w in worlds)
    delegated_max = max(w["delegated_max_regret_ns"] for w in worlds)
    comparison = dict(uniform_budget=default, uniform_max_regret_ns=uniform_max,
                      delegated_max_regret_ns=delegated_max, improvement_ns=uniform_max - delegated_max, worlds=worlds)
    comparison["pass"] = (uniform_max - delegated_max > plan["tie_margin_ns"] and
                          all(w["delegated_max_regret_ns"] <= w["uniform_max_regret_ns"] for w in worlds))
    require(encode(comparison) == encode(score["federation"]), "A9 calculation disagrees")
    routes_pass = all(controls.values()) and all(row["matched"] for row in lookups)
    receipt = dict(schema="subnetfederation-replay/1", run_id=run_id, autonomy_score_sha256=sha(score_bytes),
                   controller_pid=run["controller_pid"], default_budget=default, bundles=bundles,
                   routes=routes, lookups=lookups, controls=controls, routes_pass=routes_pass, federation=comparison)
    receipt["pass"] = routes_pass and comparison["pass"]
    with output.open("xb") as stream:
        stream.write(encode(receipt))


if __name__ == "__main__":
    if len(sys.argv) != 7:
        sys.exit("usage: federation.py problem.json RUN_ID RAW_DIR CHECKPOINT SCORE_FILE OUTPUT_FILE")
    try:
        main(Path(sys.argv[1]), sys.argv[2], *map(Path, sys.argv[3:]))
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        sys.exit(f"federation replay blocked: {exc}")
