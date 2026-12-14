# SubNetAutonomy A0–A13 qualification

## A0 · Scope and freeze

Use one disposable, operator-owned Multipass Ubuntu 24.04 VM named `sna-` followed by 14 lowercase hexadecimal digits, with 4 vCPUs and 4 GiB memory. A single guest network namespace has only loopback up. Record IPv4 and IPv6 interface and route state, prohibit default and non-loopback routes, and run Python as the unprivileged Ubuntu user. HTTP is confined to `127.0.0.1` on ephemeral ports. The four worlds share the VM and kernel. Local runs can exercise the kit. Only the specified operator run can qualify.

Freeze these files, the capture source, the runner and both scorers by a pre-run SHA-256 manifest. The canonical problem SHA-256 is `526d757b9e1f40311ba30d1b19da886ee79475b743de2704e3de46b102fa466c`. The capture module is an unchanged byte copy of the prior SubNetCalibration `guest.py`, SHA-256 `450c37e9292025cdeadb1eb8dca16704520de8283dfb3bde52e787e44eaa3928`. Invoke its `capture(plan, trial_id, budget, repeat, count)` and retain its returned trial bytes verbatim. Prior Calibration measurements inform the design, while the four new baselines alone supply measured prediction inputs. Charges are synthetic and fixed. Every holdout size is new relative to Calibration and appears once in this problem. After freeze retain failures and incomplete runs. Preserve the first eligible attempt and any changes as separate evidence.

## A1 · Fixed problem

Budgets 2, 3 and 4 are fixed strategies. For each trial a fresh ephemeral HTTP worker drains one FIFO of ascending job IDs. Every job runs the locked PBKDF2-SHA256 workload with 6,000 iterations, a 32-byte output and salt `subnetcalibration-v1`. At each full batch boundary with jobs pending it waits at least 4 ms. Each holdout uses one 50 ms empty-queue gate and one burst during that gate. Recovery runs from actual worker release until the last job finish and includes work and interbatch pauses. Baselines preload at startup.

| World | Burst sizes in execution order | Budget 2, 3, 4 charges (ms) |
| --- | --- | --- |
| W01 | 192, 156, 216, 180, 204, 168 | 0, 210, 330 |
| W02 | 276, 228, 288, 240, 264, 252 | 0, 90, 250 |
| W03 | 324, 360, 300, 348, 312, 336 | 0, 70, 100 |
| W04 | 408, 372, 432, 396, 420, 384 | 0, 120, 180 |

Plan fields and array order are fixed in `problem.json`. Each world is an independent child process of one controller and owns a fresh, separate record directory. It receives the plan and synchronization primitives and uses its own ephemeral HTTP service processes, connections and trial state. Start all four, wait until each reports ready, then release the shared startup barrier. Keep all four running through the prediction checkpoint. Align on a second barrier before the holdout. Record monotonic phase times, identities and process exits. Establish positive common overlap of all four baseline windows and of all four holdout windows.

## A2 · Baselines

In each world capture exactly three real saturated trials in budget order, with IDs `B2`, `B3`, `B4`, repeat 0 and 12 full batches each. Store a separate ordered `baseline.jsonl` per world. All worlds complete and close their own baseline files before prediction. Per world and budget, let `service_ns` be the lower median of the 12 elapsed times from first start to last finish within a batch and `tick_ns` the lower median of 11 differences between successive batch finishes. Lower median uses index `(len−1)//2` after sorting.

## A3 · Precommitted predictions and two recommendation scopes

For each budget `b` and burst `n` predict recovery `service_ns + (n/b − 1) * tick_ns` from the matching world and budget. All sizes divide by all budgets. The objective is recovery plus the matching fixed charge. The predicted case winner is a budget strictly more than the 2 ms tie margin below all other objectives, or `ABSTAIN`. All calculations use integer nanoseconds.

For each set of cases, calculate per-case regret of each fixed budget as its objective minus that case's minimum objective. Take the maximum for each budget over the set. Recommend the budget with minimum maximum regret, breaking exact ties by smaller budget. The parent recommendation covers all 24 cases and applies one fixed budget across all four worlds. Also make one independent fixed-budget recommendation over each world's six cases. Use every case for regret even if the case winner abstains.

Write and close the single aggregate `predictions.json` before the controller prints and flushes exactly one `PREDICTIONS_SHA256 <64 lowercase hex>` line. The host retains the line separately. Capture `predictions_flushed_ns` after that flush and capture `holdout_release_ns` immediately before allowing any world to start holdout. The predictions bind the problem, run ID, all four baseline files, all 24 cases and all five recommendations.

## A4 · Holdouts

For each world execute cases in plan order, repeats 1, 2, 3. For one-based case position `i` and repeat `r`, rotate [2,3,4] left by `(i+r−2) % 3` for that triplet. Keep each triplet contiguous in its own process. Capture exactly 54 holdout trials per world, 216 total. Each trial starts with fresh state and uses its exact plan ID and job count. All holdout starts follow the aggregate checkpoint.

## A5 · Raw and checkpoint contract

Use canonical UTF-8 JSON with sorted keys, compact separators and one final LF. JSONL uses one such object per line. Require exact key sets, unique keys, non-Boolean integers, lowercase SHA-256/digests, and array order specified here. Unless stated otherwise IDs are strings, decisions are budget integers or the literal `ABSTAIN`, and time values are integer nanoseconds. Score predicates are Booleans. Arrays indexed by budget always use increasing order [2,3,4]. The raw directory consists of exactly these regular files below, with W01 through W04 as the only subdirectories.

- `run.json` and `predictions.json`
- `W01/baseline.jsonl` and `W01/holdout.jsonl` and the corresponding two files for W02, W03 and W04

The checkpoint file lives outside raw and is exactly the retained stdout line with one LF. The following use field lists. Repeated object types have identical field sets.

- Trial object `{id,budget,repeat,pause_begin_ns,enqueued_ns,resume_ns,jobs}`. A job is `{job_id,start_ns,finish_ns,digest}`. A baseline has null `pause_begin_ns`. All other timestamps are strictly positive.
- Run object `{schema,problem_sha256,run_id,controller_pid,startup_release_ns,predictions_flushed_ns,holdout_release_ns,worlds}`, schema `subnetautonomy-run/1`. The worlds array is in plan order. Each row has `{id,pid,ppid,started_ns,ready_ns,baseline_started_ns,baseline_done_ns,holdout_started_ns,holdout_done_ns,ended_ns,exitcode}`. A child measures its phase start and completion immediately before and after its own capture sequences, reports its end after its final phase and exits. The controller collects all four actual exit codes. PID values are positive, distinct across all children and controller, with every child ppid equal to the controller PID and exit code 0.
- Prediction object `{schema,problem_sha256,run_id,worlds,parent}`, schema `subnetautonomy-predictions/1`. Each world object has `{id,baseline_sha256,baseline,cases,recommendation}`. Each baseline row has `{budget,service_ns,tick_ns}`. Each case row has `{id,recovery_ns,winner}`, with three recovery values in budget order. World and case arrays follow the plan. Both recommendation and parent objects have `{budget,max_regret_ns}`. The array `max_regret_ns` includes all three strategies in budget order.

## A6 · Raw integrity and timing

Validate filenames, exact canonical bytes, fixed schedules and complete records. Validate all trial identity values, complete job conservation and ascending job IDs 1 through the admitted count. Independently regenerate each fixed job digest. Require `enqueued_ns <= resume_ns <= jobs[0].start_ns` in every record. For holdout also require `pause_begin_ns <= enqueued_ns < pause_begin_ns + interruption_ns <= resume_ns`. Require every start before its finish and after or at the preceding finish. At a batch boundary the next job starts no earlier than the last finish plus `batch_pause_ns`.

Within a world each preceding trial finishes no later than the next trial's `enqueued_ns` in the baseline or `pause_begin_ns` in holdout. Require `started_ns <= ready_ns <= startup_release_ns <= baseline_started_ns <= baseline_done_ns <= predictions_flushed_ns <= holdout_release_ns <= holdout_started_ns <= holdout_done_ns <= ended_ns`. The baseline interval contains the first enqueue through last finish and the holdout interval contains the first pause through last finish, inclusive. The common overlap test uses `max(started) < min(done)` with the four phase start/completion values independently for each phase. Check that the exact input hash matches, the single checkpoint matches the full prediction file and the reconstructed predictions match that file byte for byte. Timestamp and PID evidence is interpreted jointly with the frozen runner and operator records.

## A7 · Observations and abstention

Observed recovery for a case and budget is the median of its three recovery durations. A prediction is within tolerance iff `5 * abs(predicted − observed) <= observed`. For each repeat, compare charged objectives within its three-trial triplet. For a candidate budget in a repeat, its lead is the lowest alternative objective minus its own objective. Record each budget's interval from minimum to maximum lead across the three repeats. A case is empirically decisive for a budget iff its minimum lead is strictly above the 2 ms margin. Otherwise the observed winner is `ABSTAIN`. The intervals describe repeat spread.

Count winner accuracy as predicted winners matching observed decisive winners divided by observed decisive cases. A predicted abstention on an observed decisive case is counted in the denominator without a correct hit. Report predicted and observed coverage, both abstention counts and decisive observed wins by budget globally and per world.

## A8 · Holdout validation of recommendations

Using observed median recoveries plus charges, recompute each budget's maximum-case regret and the observed minimax recommendation at all five scopes. Compare each frozen budget with its observed minimax budget. Record the observed regret vector as well as the frozen choice so its realized maximum regret remains directly recoverable. No holdout values change the frozen decisions.

## A9 · Sensitivity and federation candidate

Apply four one-change scenarios in this order `cost-80`, `cost-120`, `margin-0`, `margin-4ms`. The first two use `charges_ns * 4 // 5` and `charges_ns * 6 // 5`. The latter change the margin to 0 and 4,000,000 ns. Recompute winner coverage, accuracy and all minimax choices for predicted and observed results. Keep the same recoveries and records. Report sensitivity separately from the qualification thresholds.

For the federation candidate compare the observed maximum regret of the frozen uniform parent choice with the frozen routing of each world to its own recommendation. Within each world look up both budgets in that world's observed regret vector. Global policy regret is the maximum over the four world regrets. The candidate passes the numeric test if every delegated world regret is at most its uniform parent regret and global delegated regret is strictly more than 2 ms below global uniform regret.

## A10 · Empirical gates and score contract

Report all of the following empirical predicates and require every one for an empirical PASS.

- `within_tolerance` requires at least 20 of 24 within-tolerance cases for each of budgets 2, 3 and 4.
- `decisive_coverage` requires at least 18 of 24 empirically decisive cases and at least 4 of 6 in each world.
- `strategy_coverage` requires at least four empirically decisive wins per budget across the 24 cases.
- `winner_accuracy` requires `10 * correct >= 9 * observed_decisive`.
- `recommendations` requires equality of frozen and observed minimax budgets for the parent and all four worlds.

An integrity-valid raw score uses schema `subnetautonomy-score/1` and exact field sets below. The raw score is computed using the same CLI for Engineering and Formal, `python3 -IB SCORE.py problem.json RUN_ID RAW_DIR CHECKPOINT_FILE FRESH_SCORE_FILE`. Exit 0 and emit the score for both empirical outcomes. Reject invalid raw inputs with nonzero exit and no score. Overall eligibility is verified separately.

- Top-level `{schema,run_id,source,parent,worlds,sensitivity,federation,checks,empirical_pass}`. The `checks` object has the five predicate names above and `empirical_pass` is their conjunction.
- Source `{problem_sha256,run_sha256,predictions_sha256,checkpoint_sha256,worlds}`. Source worlds are `{id,baseline_sha256,holdout_sha256}` in plan order.
- Parent `{summary,predicted,observed}`. Each score world is `{id,summary,predicted,observed,cases}` ordered by plan. Each predicted or observed object is a recommendation object as in A5. Summary `{cases,within,predicted_decisive,predicted_abstentions,observed_decisive,observed_abstentions,observed_wins,correct}`, with three-element `within` and `observed_wins` arrays and integer counts elsewhere.
- Each score case is `{id,predicted_ns,observed_ns,within,predicted,observed,lead_ns}`. The `predicted_ns` and `observed_ns` arrays are uncharged recovery. `within` is a Boolean array. `predicted` and `observed` are winner decisions. `lead_ns` is a three-element array of `[minimum,maximum]` observed lead intervals, in budget order.
- Each sensitivity object is `{id,parent,worlds}`. This parent has `{predicted_decisive,observed_decisive,correct,predicted_budget,observed_budget}`. Each world here has the same fields plus `id`.
- Federation candidate `{uniform_budget,uniform_max_regret_ns,delegated_max_regret_ns,improvement_ns,worlds,pass}`, with worlds `{id,delegated_budget,uniform_max_regret_ns,delegated_max_regret_ns}` in plan order. Improvement is uniform regret minus delegated regret. The `pass` field is the numeric test from A9.

## A11 · Independent review and negative controls

Use the Calibration host runner as the basis for ownership, inventory, isolated entrypoint, checkpoint capture, evidence retrieval, manifests and narrowly targeted cleanup. Guest invocation is `python3 -IB run.py problem.json RUN_ID RAW_DIR`. The host supplies the VM name as RUN_ID. Verify manifest, archive and exact problem identity, the same image and boot across acquisition and cleanup, deployed file digests before and after capture, 4-vCPU and 4-GiB configuration, untouched comparison inventory, expected unprivileged worker identity, namespace interface and route evidence, and exact correspondence of guest stdout with the retained checkpoint. Capture logs and SHA-256 hashes before cleanup. Remove the owned VM only, confirm its absence and retain the logs and receipts including cleanup. Separate capture, replay, operator eligibility and empirical decisions.

Engineering and Formal obtain the frozen kit and raw evidence. Formal gets the retained checkpoint and independent operator return digest, with Engineering scoring withheld until Formal seals its first result. Compare canonical complete score bytes after both independently finish and verify deterministic replay by repeating with identical input and fresh output. Each scorer must reject six separately modified inputs with no score output. Change checkpoint, change prediction bytes, remove a holdout line, swap two jobs, substitute one world's complete baseline for another and alter run timing so one holdout starts before the checkpoint. Refresh applicable inner digests and checkpoints for the baseline substitution control so semantic validation is exercised. Retain commands, statuses, raw digests and controls. Treat archives as inert data and validate paths and entry types before reading.

## A12 · Qualification and conditional SubNetFederation

Autonomy qualifies when operator evidence, cleanup, offline integrity, agreement, replay and negative controls all pass and the empirical score passes. Record those as distinct conditions. Record the precise pending condition if eligible evidence has yet to arrive. An eligible empirical failure is a measured outcome.

Only after an eligible Autonomy PASS, evaluate Federation as a scoped parent-child process hierarchy within this VM. The one controller is the parent, with four exact child world IDs and distinct PID/runtime receipts. The parent's default policy is its frozen uniform budget. Its optional delegation is the exact map from the four world IDs to each frozen local budget. Validate exact matches against the plan, each world's distinct evidence bundle and the aggregate digest. Exercise lookups for all four worlds and rejection of an unknown world, duplicate world or swapped world-to-source binding. No additional service, peer links or VM topology is introduced. The captured all-strategy holdouts support an offline policy replay on identical observations. The Federation receipt records the source Autonomy score SHA-256, route/control results, and the A9 policy comparison. Qualify the scoped hierarchy only if route/control validation and the A9 numeric test both pass. Otherwise record the applicable pending or measured result.

## A13 · Private release

After eligible Autonomy qualification and successful fresh recovery, verify private custody before writing. Preserve the source anchor, manifest, source commit, recovery instructions and evidence digest and keep raw evidence and operator-specific details out of Git. Verify the private tag target and released artifact digest by independent readback. If private publication is unavailable preserve a verified local recovery bundle and leave this gate pending. Federation has separate conditional qualification and custody. Limit both results to this controlled workload and the evidenced single-VM scope.
