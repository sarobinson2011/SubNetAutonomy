#!/usr/bin/env python3
"""Independent offline verifier for the fixed SubNetAutonomy A0–A10 contract.

Usage: python3 -IB formal.py problem.json RUN_ID RAW_DIR CHECKPOINT_FILE FRESH_SCORE_FILE
The exit status certifies only offline integrity and creation of a score. Operator
eligibility, repeatability and the empirical decision are separate questions.
"""
import hashlib
import json
import re
import stat
import sys
from functools import lru_cache
from pathlib import Path


PROBLEM = '526d757b9e1f40311ba30d1b19da886ee79475b743de2704e3de46b102fa466c'
BUDGETS = (2, 3, 4)
ABSTAIN = 'ABSTAIN'
TRIAL = 'id budget repeat pause_begin_ns enqueued_ns resume_ns jobs'
JOB = 'job_id start_ns finish_ns digest'
RUN = ('schema problem_sha256 run_id controller_pid startup_release_ns '
       'predictions_flushed_ns holdout_release_ns worlds')
PHASES = ('started_ns ready_ns baseline_started_ns baseline_done_ns '
          'holdout_started_ns holdout_done_ns ended_ns')
WORLD = 'id pid ppid exitcode ' + PHASES


class Invalid(ValueError):
    """One or more offline integrity conditions failed."""


def require(ok, reason):
    if not ok:
        raise Invalid(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'),
                       allow_nan=False) + '\n').encode('utf-8')


def unique_fields(pairs):
    result = dict(pairs)
    require(len(pairs) == len(result), 'duplicate JSON key')
    return result


def invalid_number(_):
    raise Invalid('non-integer JSON number')


def decode(data):
    value = json.loads(data.decode('utf-8'), object_pairs_hook=unique_fields,
                       parse_float=invalid_number, parse_constant=invalid_number)
    require(canonical(value) == data, 'noncanonical JSON bytes')
    return value


def fields(value, names):
    require(type(value) is dict and value.keys() == set(names.split()),
            'wrong object shape for ' + names)


def number(value, expected=None):
    require(type(value) is int, 'expected an integer')
    if expected is None:
        require(value > 0, 'nonpositive timestamp or PID')
    else:
        require(value == expected, 'unexpected integer value')
    return value


def read_file(path):
    require(stat.S_ISREG(path.lstat().st_mode), 'expected regular file ' + str(path))
    return path.read_bytes()


def directory(path, names):
    require(stat.S_ISDIR(path.lstat().st_mode), 'expected directory ' + str(path))
    require({p.name for p in path.iterdir()} == set(names),
            'wrong directory contents in ' + str(path))


def records(data, count):
    lines = data.split(b'\n')
    require(len(lines) == count + 1 and lines[-1] == b'', 'wrong JSONL length')
    for line in lines[:-1]:
        yield decode(line + b'\n')


def windows(run, run_id, ids):
    fields(run, RUN)
    require(run['schema'] == 'subnetautonomy-run/1'
            and run['problem_sha256'] == PROBLEM and run['run_id'] == run_id,
            'run identity mismatch')
    controller = number(run['controller_pid'])
    pids = {controller}
    release = number(run['startup_release_ns'])
    checkpoint = number(run['predictions_flushed_ns'])
    holdout = number(run['holdout_release_ns'])
    rows = run['worlds']
    require(type(rows) is list and len(rows) == len(ids), 'wrong world count')
    for row, name in zip(rows, ids):
        fields(row, WORLD)
        require(row['id'] == name, 'unexpected world or world order')
        pid = number(row['pid'])
        require(pid not in pids, 'reused process identity')
        pids.add(pid)
        number(row['ppid'], controller)
        number(row['exitcode'], 0)
        start, ready, b0, b1, h0, h1, end = (
            number(row[k]) for k in PHASES.split())
        require(start <= ready <= release <= b0 <= b1 <= checkpoint
                <= holdout <= h0 <= h1 <= end, name + ' phase ordering')
    for phase in ('baseline', 'holdout'):
        require(max(row[phase + '_started_ns'] for row in rows)
                < min(row[phase + '_done_ns'] for row in rows),
                'no common ' + phase + ' interval')
    return rows


@lru_cache(maxsize=432)
def job_digest(job_id, iterations):
    password = str(job_id).encode('ascii')
    return hashlib.pbkdf2_hmac('sha256', password, b'subnetcalibration-v1',
                               iterations, dklen=32).hex()


def inspect_trial(plan, trial, name, budget, repeat, count, earliest, deadline):
    fields(trial, TRIAL)
    require(trial['id'] == name, 'out of schedule at ' + name)
    number(trial['budget'], budget)
    number(trial['repeat'], repeat)
    enqueue = number(trial['enqueued_ns'])
    resume = number(trial['resume_ns'])
    require(enqueue <= resume, name + ' release before admission')
    pause = trial['pause_begin_ns']
    if repeat:
        gate_end = number(pause) + plan['interruption_ns']
        require(earliest <= pause <= enqueue < gate_end <= resume,
                name + ' interruption timing')
    else:
        require(pause is None and earliest <= enqueue, name + ' baseline timing')

    jobs = trial['jobs']
    require(type(jobs) is list and len(jobs) == count, name + ' job count')
    previous = resume
    for offset, job in enumerate(jobs):
        fields(job, JOB)
        number(job['job_id'], offset + 1)
        require(job['digest'] == job_digest(offset + 1, plan['pbkdf2_iterations']),
                name + ' workload digest')
        start = number(job['start_ns'])
        finish = number(job['finish_ns'])
        gap = plan['batch_pause_ns'] if offset and offset % budget == 0 else 0
        require(previous + gap <= start < finish, name + ' job or batch timing')
        previous = finish
    require(previous <= deadline, name + ' extends beyond phase')
    return previous


def middle(values):
    return sorted(values)[(len(values) - 1) // 2]


def calibration(plan, times, data):
    earliest = times['baseline_started_ns']
    estimates = []
    for budget, record in zip(BUDGETS, records(data, len(BUDGETS))):
        earliest = inspect_trial(plan, record, 'B' + str(budget), budget, 0,
                                 budget * plan['baseline_batches'], earliest,
                                 times['baseline_done_ns'])
        jobs = record['jobs']
        first = [job['start_ns'] for job in jobs[::budget]]
        last = [job['finish_ns'] for job in jobs[budget - 1::budget]]
        services = [y - x for x, y in zip(first, last)]
        ticks = [y - x for x, y in zip(last, last[1:])]
        estimates.append(dict(budget=budget, service_ns=middle(services),
                              tick_ns=middle(ticks)))
    return estimates


def measurements(plan, world, times, data):
    earliest = times['holdout_started_ns']
    count = len(world['cases']) * plan['repeats'] * len(BUDGETS)
    stream = records(data, count)
    measured = []
    for pos, case in enumerate(world['cases']):
        repeats = []
        for r in range(plan['repeats']):
            rotation = (pos + r) % len(BUDGETS)
            triplet = {}
            for budget in BUDGETS[rotation:] + BUDGETS[:rotation]:
                trial = next(stream)
                earliest = inspect_trial(plan, trial, case['id'], budget, r + 1,
                                         case['jobs'], earliest,
                                         times['holdout_done_ns'])
                triplet[budget] = earliest - trial['resume_ns']
            repeats.append([triplet[b] for b in BUDGETS])
        measured.append(repeats)
    return measured


def add_cost(durations, costs):
    return [time + cost for time, cost in zip(durations, costs)]


def leads(objectives):
    return [min(objectives[:j] + objectives[j + 1:]) - own
            for j, own in enumerate(objectives)]


def decision(min_leads, margin):
    return next((b for b, lead in zip(BUDGETS, min_leads) if lead > margin),
                ABSTAIN)


def minimax(rows):
    regrets = [[x - min(row) for x in row] for row in rows]
    worst = [max(column) for column in zip(*regrets)]
    chosen = BUDGETS[worst.index(min(worst))]
    return dict(budget=chosen, max_regret_ns=worst)


def reconstruct(plan, run_id, times, baselines):
    worlds, total = [], []
    for world, row, raw in zip(plan['worlds'], times, baselines):
        estimates = calibration(plan, row, raw)
        cases, local = [], []
        for case in world['cases']:
            predicted = [e['service_ns'] + (case['jobs'] // e['budget'] - 1)
                         * e['tick_ns'] for e in estimates]
            objective = add_cost(predicted, world['charges_ns'])
            local.append(objective)
            winner = decision(leads(objective), plan['tie_margin_ns'])
            cases.append(dict(id=case['id'], recovery_ns=predicted, winner=winner))
        worlds.append(dict(id=world['id'], baseline_sha256=sha(raw),
                           baseline=estimates, cases=cases,
                           recommendation=minimax(local)))
        total.extend(local)
    return dict(schema='subnetautonomy-predictions/1', problem_sha256=PROBLEM,
                run_id=run_id, worlds=worlds, parent=minimax(total))


def summarize(cases):
    pd = sum(c['predicted'] != ABSTAIN for c in cases)
    od = sum(c['observed'] != ABSTAIN for c in cases)
    return dict(cases=len(cases),
                within=[sum(column) for column in zip(*(c['within'] for c in cases))],
                predicted_decisive=pd, predicted_abstentions=len(cases) - pd,
                observed_decisive=od, observed_abstentions=len(cases) - od,
                observed_wins=[sum(c['observed'] == b for c in cases) for b in BUDGETS],
                correct=sum(c['predicted'] == c['observed'] != ABSTAIN for c in cases))


def evaluate(plan, frozen, measured, multiplier, margin):
    worlds, all_cases, all_pred, all_obs = [], [], [], []
    for world, prediction, trials in zip(plan['worlds'], frozen['worlds'], measured):
        charges = [c * multiplier // 5 for c in world['charges_ns']]
        cases, pred, obs = [], [], []
        for case, triplets in zip(prediction['cases'], trials):
            p = case['recovery_ns']
            o = [middle(column) for column in zip(*triplets)]
            pred.append(add_cost(p, charges))
            obs.append(add_cost(o, charges))
            bounds = [[min(group), max(group)] for group in zip(*(
                leads(add_cost(t, charges)) for t in triplets))]
            cases.append(dict(
                id=case['id'], predicted_ns=p, observed_ns=o,
                within=[5 * abs(x - y) <= y for x, y in zip(p, o)],
                predicted=decision(leads(pred[-1]), margin),
                observed=decision([lo for lo, hi in bounds], margin), lead_ns=bounds))
        worlds.append(dict(id=world['id'], cases=cases, summary=summarize(cases),
                           predicted=minimax(pred), observed=minimax(obs)))
        all_cases.extend(cases)
        all_pred.extend(pred)
        all_obs.extend(obs)
    parent = dict(summary=summarize(all_cases), predicted=minimax(all_pred),
                  observed=minimax(all_obs))
    return parent, worlds


def brief(scope):
    result = {k: scope['summary'][k]
              for k in ('predicted_decisive', 'observed_decisive', 'correct')}
    result.update(predicted_budget=scope['predicted']['budget'],
                  observed_budget=scope['observed']['budget'])
    if 'id' in scope:
        result['id'] = scope['id']
    return result


def federation(parent, worlds, margin):
    uniform = parent['predicted']['budget']
    rows = []
    for world in worlds:
        delegated = world['predicted']['budget']
        regret = world['observed']['max_regret_ns']
        rows.append(dict(id=world['id'], delegated_budget=delegated,
                         uniform_max_regret_ns=regret[BUDGETS.index(uniform)],
                         delegated_max_regret_ns=regret[BUDGETS.index(delegated)]))
    u = max(r['uniform_max_regret_ns'] for r in rows)
    d = max(r['delegated_max_regret_ns'] for r in rows)
    result = dict(uniform_budget=uniform, uniform_max_regret_ns=u,
                  delegated_max_regret_ns=d, improvement_ns=u - d, worlds=rows)
    result['pass'] = u - d > margin and all(
        r['delegated_max_regret_ns'] <= r['uniform_max_regret_ns'] for r in rows)
    return result


def score(plan, source, frozen, measured):
    margin = plan['tie_margin_ns']
    parent, worlds = evaluate(plan, frozen, measured, 5, margin)
    summary = parent['summary']
    checks = dict(
        within_tolerance=min(summary['within']) >= 20,
        decisive_coverage=summary['observed_decisive'] >= 18 and all(
            w['summary']['observed_decisive'] >= 4 for w in worlds),
        strategy_coverage=min(summary['observed_wins']) >= 4,
        winner_accuracy=10 * summary['correct'] >= 9 * summary['observed_decisive'],
        recommendations=all(s['predicted']['budget'] == s['observed']['budget']
                            for s in [parent] + worlds))
    sensitivity = []
    for label, multiplier, limit in (
            ('cost-80', 4, margin), ('cost-120', 6, margin),
            ('margin-0', 5, 0), ('margin-4ms', 5, 4_000_000)):
        p, ws = evaluate(plan, frozen, measured, multiplier, limit)
        sensitivity.append(dict(id=label, parent=brief(p), worlds=list(map(brief, ws))))
    return dict(schema='subnetautonomy-score/1', run_id=frozen['run_id'], source=source,
                parent=parent, worlds=worlds, sensitivity=sensitivity,
                federation=federation(parent, worlds, margin), checks=checks,
                empirical_pass=all(checks.values()))


def verify(problem, run_id, raw, checkpoint, destination):
    problem_bytes = read_file(problem)
    require(sha(problem_bytes) == PROBLEM, 'problem digest mismatch')
    plan = decode(problem_bytes)
    require(re.fullmatch(r'sna-[0-9a-f]{14}', run_id), 'bad run ID')
    ids = [world['id'] for world in plan['worlds']]
    directory(raw, ['run.json', 'predictions.json'] + ids)
    for name in ids:
        directory(raw / name, ['baseline.jsonl', 'holdout.jsonl'])
    for external in (checkpoint, destination):
        require(raw.resolve() not in external.resolve().parents, 'path inside raw')
    run = read_file(raw / 'run.json')
    times = windows(decode(run), run_id, ids)
    predictions = read_file(raw / 'predictions.json')
    retained = read_file(checkpoint)
    require(retained == ('PREDICTIONS_SHA256 ' + sha(predictions) + '\n').encode('ascii'),
            'checkpoint mismatch')

    baselines = [read_file(raw / name / 'baseline.jsonl') for name in ids]
    require(len({sha(base) for base in baselines}) == len(ids),
            'reused baseline evidence across worlds')
    frozen = reconstruct(plan, run_id, times, baselines)
    # Exact reconstruction also enforces every key, type and byte in predictions.
    require(predictions == canonical(frozen), 'prediction reconstruction failed')
    source = dict(problem_sha256=PROBLEM, run_sha256=sha(run),
                  predictions_sha256=sha(predictions), checkpoint_sha256=sha(retained),
                  worlds=[])
    measured = []
    for world, row, base in zip(plan['worlds'], times, baselines):
        raw_holdout = read_file(raw / world['id'] / 'holdout.jsonl')
        measured.append(measurements(plan, world, row, raw_holdout))
        source['worlds'].append(dict(id=world['id'], baseline_sha256=sha(base),
                                     holdout_sha256=sha(raw_holdout)))
    encoded = canonical(score(plan, source, frozen, measured))
    with destination.open('xb') as output:
        output.write(encoded)


if __name__ == '__main__':
    if len(sys.argv) != 6:
        sys.exit('usage: formal.py problem.json RUN_ID RAW_DIR CHECKPOINT_FILE FRESH_SCORE_FILE')
    try:
        verify(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]),
               Path(sys.argv[4]), Path(sys.argv[5]))
    except (OSError, ValueError, OverflowError, RecursionError) as error:
        sys.exit('rejected: ' + str(error))
