#!/usr/bin/env python3
"""Capture the locked SubNetCalibration experiment. Run inside the prepared namespace."""

import hashlib
import json
import multiprocessing
import sys
import time
from collections import deque
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from time import monotonic_ns

HOST = "127.0.0.1"
PLAN_SHA256 = "8e68cbfe35a2d8ed498ae2172395e014b7f77dd9dfb463710af14cde785f9bea"
TIMEOUT = 30


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def wait_until(deadline_ns):
    while (remaining := deadline_ns - monotonic_ns()) > 0:
        time.sleep(remaining / 1_000_000_000)


class Worker:
    """One trial. The HTTP service thread owns the gate and the entire FIFO."""

    def __init__(self, plan, trial_id, budget, repeat, count):
        self.plan = plan
        self.count = count
        self.fifo = deque()
        self.record = dict(id=trial_id, budget=budget, repeat=repeat,
                           pause_begin_ns=None, jobs=[])

    def pause(self):
        if self.fifo or self.record["pause_begin_ns"] is not None or not self.record["repeat"]:
            raise RuntimeError("invalid gate request")
        self.record["pause_begin_ns"] = monotonic_ns()

    def admit_and_drain(self, count):
        record = self.record
        if count != self.count or "enqueued_ns" in record:
            raise RuntimeError("invalid admission")
        self.fifo.extend(range(1, count + 1))
        record["enqueued_ns"] = monotonic_ns()
        if record["repeat"]:
            deadline = record["pause_begin_ns"] + self.plan["interruption_ns"]
            if record["enqueued_ns"] >= deadline:
                raise RuntimeError("burst missed the interruption deadline")

        budget = record["budget"]
        pause_ns = self.plan["batch_pause_ns"]
        iterations = self.plan["pbkdf2_iterations"]
        jobs = record["jobs"]
        if record["repeat"]:
            wait_until(deadline)
        record["resume_ns"] = monotonic_ns()
        while self.fifo:
            job_id = self.fifo.popleft()
            start_ns = monotonic_ns()
            digest = hashlib.pbkdf2_hmac("sha256", str(job_id).encode("ascii"),
                                         b"subnetcalibration-v1", iterations, dklen=32)
            finish_ns = monotonic_ns()
            jobs.append(dict(job_id=job_id, start_ns=start_ns, finish_ns=finish_ns,
                             digest=digest.hex()))
            if self.fifo and len(jobs) % budget == 0:
                wait_until(finish_ns + pause_ns)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        worker = self.server.worker
        if self.path == "/pause":
            worker.pause()
            self.reply(b"OK")
        elif self.path == "/burst" and worker.record["pause_begin_ns"] is not None:
            length = int(self.headers["Content-Length"])
            worker.admit_and_drain(int(self.rfile.read(length)))
            self.reply(encode(worker.record))
        else:
            self.send_error(400)

    def do_GET(self):
        worker = self.server.worker
        if self.path == "/baseline" and not worker.record["repeat"]:
            self.reply(encode(worker.record))
        else:
            self.send_error(400)


def serve(ready, plan, trial_id, budget, repeat, count):
    with HTTPServer((HOST, 0), Handler) as server:
        server.timeout = TIMEOUT
        server.worker = Worker(plan, trial_id, budget, repeat, count)
        ready.send(server.server_port)
        ready.close()
        if repeat:
            server.handle_request()  # Gate control while empty.
        else:
            server.worker.admit_and_drain(count)  # Preload at startup, before any GET.
        server.handle_request()


def request(port, method, path, body=None):
    conn = HTTPConnection(HOST, port, timeout=TIMEOUT)
    try:
        conn.request(method, path, body)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"{path} returned HTTP {response.status}")
        return response.read()
    finally:
        conn.close()


def capture(plan, trial_id, budget, repeat, count):
    ctx = multiprocessing.get_context("fork")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=serve, args=(writer, plan, trial_id, budget, repeat, count))
    process.start()
    writer.close()
    try:
        if not reader.poll(TIMEOUT):
            raise TimeoutError("service did not start")
        port = reader.recv()
        if repeat:
            if request(port, "POST", "/pause") != b"OK":
                raise RuntimeError("gate control failed")
            data = request(port, "POST", "/burst", str(count).encode("ascii"))
        else:
            data = request(port, "GET", "/baseline")
        process.join(TIMEOUT)
        if process.exitcode != 0:
            raise RuntimeError(f"service did not exit cleanly for {trial_id}")
        return data
    finally:
        reader.close()
        if process.is_alive():
            process.terminate()
        process.join()
        process.close()


def lower_median(values):
    return sorted(values)[(len(values) - 1) // 2]


def predict(plan, baseline_bytes):
    baseline = []
    for line in baseline_bytes.splitlines():
        record = json.loads(line)
        b, jobs = record["budget"], record["jobs"]
        starts = [job["start_ns"] for job in jobs[::b]]
        ends = [job["finish_ns"] for job in jobs[b - 1::b]]
        service = lower_median([end - start for start, end in zip(starts, ends)])
        tick = lower_median([end - prev for prev, end in zip(ends, ends[1:])])
        baseline.append(dict(budget=b, service_ns=service, tick_ns=tick))

    cases = []
    margin = plan["tie_margin_ns"]
    for case in plan["cases"]:
        p2, p3 = [row["service_ns"] + (case["jobs"] // row["budget"] - 1) * row["tick_ns"]
                  for row in baseline]
        difference = p2 - (p3 + plan["cost_3_ns"])
        winner = 3 if difference > margin else 2 if difference < -margin else "INCONCLUSIVE"
        cases.append(dict(id=case["id"], recovery_2_ns=p2, recovery_3_ns=p3, winner=winner))
    return encode(dict(schema="subnetcalibration-predictions/1", plan_sha256=PLAN_SHA256,
                       baseline_sha256=sha(baseline_bytes), baseline=baseline, cases=cases))


def main(plan_path, output):
    raw = plan_path.read_bytes()
    if sha(raw) != PLAN_SHA256:
        raise ValueError("plan does not match the locked SHA-256")
    plan = json.loads(raw)
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("use a new or empty output directory")

    baseline = output / "baseline.jsonl"
    with baseline.open("xb") as stream:
        for budget in plan["budgets"]:
            stream.write(capture(plan, f"B{budget}", budget, 0, plan["baseline_batches"] * budget))

    predictions = output / "predictions.json"
    with predictions.open("xb") as stream:
        stream.write(predict(plan, baseline.read_bytes()))
    print("PREDICTIONS_SHA256", sha(predictions.read_bytes()), flush=True)

    with (output / "holdout.jsonl").open("xb") as stream:
        for position, case in enumerate(plan["cases"], 1):
            for repeat in range(1, plan["repeats"] + 1):
                budgets = plan["budgets"]
                if (position + repeat) % 2:
                    budgets = reversed(budgets)
                for budget in budgets:
                    stream.write(capture(plan, case["id"], budget, repeat, case["jobs"]))
                    stream.flush()


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: python3 -IB guest.py plan.json OUTPUT_DIR")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
