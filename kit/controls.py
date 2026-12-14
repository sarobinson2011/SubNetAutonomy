"""A11. Run only after Formal has sealed its first score. Inputs stay untouched."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

KIT = Path(__file__).resolve().parent
PLAN = "526d757b9e1f40311ba30d1b19da886ee79475b743de2704e3de46b102fa466c"
SCORERS = ("formal.py", "score.py")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(raw, checkpoint):
    worlds = {"W01", "W02", "W03", "W04"}
    root_files = {"run.json", "predictions.json"}
    pair = {"baseline.jsonl", "holdout.jsonl"}
    require(not raw.is_symlink() and {p.name for p in raw.iterdir()} == worlds | root_files, "raw layout")
    names = root_files.copy()
    for name in worlds:
        path = raw / name
        require(not path.is_symlink() and {p.name for p in path.iterdir()} == pair, "world layout")
        names.update(f"{name}/{leaf}" for leaf in pair)
    paths = {"raw/" + name: raw / name for name in names}
    paths["checkpoint.txt"] = checkpoint
    require(all(p.is_file() and not p.is_symlink() for p in paths.values()), "expected regular files")
    return {key: path.read_bytes() for key, path in paths.items()}


def mutations(data):
    """Each patch applies independently to the same pristine snapshot."""
    cp = "checkpoint.txt"
    checkpoint = data[cp]
    index = len(b"PREDICTIONS_SHA256 ")
    other = b"0" if checkpoint[index:index+1] != b"0" else b"1"
    yield "checkpoint", {cp: checkpoint[:index] + other + checkpoint[index+1:]}

    p = "raw/predictions.json"

    def rebound(predictions):
        payload = encode(predictions)
        return {p: payload, cp: ("PREDICTIONS_SHA256 " + sha(payload) + "\n").encode()}

    # A valid replacement checkpoint forces actual reconstruction of the forecast.
    predictions = json.loads(data[p])
    predictions["worlds"][0]["cases"][0]["recovery_ns"][0] += 1
    yield "prediction", rebound(predictions)

    holdout = "raw/W01/holdout.jsonl"
    trials = data[holdout].splitlines(keepends=True)
    yield "missing_holdout", {holdout: b"".join(trials[:-1])}
    first = json.loads(trials[0])
    jobs = first["jobs"]
    jobs[0], jobs[1] = jobs[1], jobs[0]
    yield "job_order", {holdout: encode(first) + b"".join(trials[1:])}

    replacement = data["raw/W02/baseline.jsonl"]
    predictions = json.loads(data[p])
    predictions["worlds"][0]["baseline_sha256"] = sha(replacement)
    yield "world_baseline", {"raw/W01/baseline.jsonl": replacement, **rebound(predictions)}

    run = json.loads(data["raw/run.json"])
    run["worlds"][0]["holdout_started_ns"] = run["predictions_flushed_ns"] - 1
    yield "early_holdout", {"raw/run.json": encode(run)}


def execute(scorer, plan, run_id, data, pristine):
    with tempfile.TemporaryDirectory(prefix="autonomy-control-") as scratch:
        root = Path(scratch)
        for name, payload in data.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        output = root / "result.json"
        cmd = [sys.executable, "-IB", str(KIT / scorer), str(plan), run_id,
               str(root / "raw"), str(root / "checkpoint.txt"), str(output)]
        row = dict(scorer=scorer, command=cmd)
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=300, stdin=subprocess.DEVNULL)
            row.update(status=proc.returncode, stdout=proc.stdout.decode(errors="replace"),
                       stderr=proc.stderr.decode(errors="replace"))
        except (OSError, subprocess.TimeoutExpired) as exc:
            row.update(status=None, error=str(exc))
        exists = os.path.lexists(output)
        row["output_exists"] = exists
        if output.is_file() and not output.is_symlink():
            row["score_sha256"] = sha(output.read_bytes())
        status = row["status"]
        if pristine:
            row["pass"] = status == 0 and "score_sha256" in row and output.stat().st_size > 0
        else:
            row["pass"] = status is not None and 0 < status < 128 and not exists
        return row


def main(plan, run_id, raw, checkpoint, out):
    require(not os.path.lexists(out) and not out.resolve().is_relative_to(raw.resolve()), "fresh output outside raw required")
    require(sha(plan.read_bytes()) == PLAN, "wrong problem")
    source = snapshot(raw, checkpoint)
    report = dict(schema="subnetautonomy-controls/1", run_id=run_id, problem_sha256=PLAN,
                  scorers_sha256={s: sha((KIT / s).read_bytes()) for s in SCORERS}, controls=[])

    def run(name, patch):
        trial = {**source, **patch}
        require(all(source[key] != value for key, value in patch.items()), "ineffective mutation: " + name)
        attempts = [execute(s, plan, run_id, trial, not patch) for s in SCORERS]
        return {"id": name, "changed": sorted(patch), "sha256": {k: sha(v) for k, v in trial.items()},
                "attempts": attempts, "pass": all(a["pass"] for a in attempts)}

    positive = report["positive"] = run("unmodified", {})
    positive["pass"] = positive["pass"] and len({r["score_sha256"] for r in positive["attempts"]}) == 1
    if positive["pass"]:
        for name, patch in mutations(source):
            report["controls"].append(run(name, patch))
    report["inputs_unchanged"] = (
        source == snapshot(raw, checkpoint) and sha(plan.read_bytes()) == PLAN and
        report["scorers_sha256"] == {s: sha((KIT / s).read_bytes()) for s in SCORERS})
    report["pass"] = (positive["pass"] and report["inputs_unchanged"] and
                      len(report["controls"]) == 6 and all(c["pass"] for c in report["controls"]))
    with out.open("xb") as stream:
        stream.write(encode(report))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    if len(sys.argv) != 6:
        sys.exit("usage: controls.py problem.json RUN_ID RAW_DIR CHECKPOINT OUTPUT_FILE")
    try:
        sys.exit(main(Path(sys.argv[1]).absolute(), sys.argv[2], *map(Path, sys.argv[3:])))
    except (OSError, ValueError, TypeError, KeyError, IndexError) as exc:
        sys.exit(f"control inputs invalid: {exc}")
