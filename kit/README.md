# SubNetAutonomy RC1 · Private Ubuntu experiment

Run the verified kit once from a fresh directory. Use Ubuntu with Multipass, KVM, at least four CPUs, 6 GiB available memory and 10 GiB free disk. Keep the host lightly loaded. The host uses one disposable Ubuntu 24.04 guest, four virtual CPUs, 4 GiB RAM and an 8 GiB disk. The four child processes share that guest, kernel, clock and loopback namespace. They own distinct live workers, HTTP connections and evidence paths. No workload service is published. This is a same-host test.

The outer directory holds SubNetAutonomy-rc1.zip alongside its extraction in kit/. Run bash kit/start.sh with the separately supplied ZIP SHA-256. The background runner holds the operator lock and writes status.json, runner.log and one return archive. The watcher can be interrupted without stopping the experiment. Preserve the whole folder, including failures. Return the archive and its printed digest privately. Do not repeat an eligible attempt or purge other VMs. An unverified owner or boot causes the runner to leave the instance in place for review.

## Frozen scope

ANCHOR.md defines the gates. problem.json is the sole fixed scenario input. The guest measures saturated service, predicts three strategies and commits a parent choice and four local choices before the interrupted trials. The host records the flushed digest. Job identifiers in the pinned workload are unpadded ASCII decimal strings. The objective includes fixed synthetic time penalties. The results are advisory. They cannot establish physical host independence, economic optimality or generalisation to other applications. The record depends on a trusted operator and local clocks.

The prior SubNetCalibration C0–C6 bundle (723d08c48370ac85eac8cea1f6abc3efeb1c475b02b90ce2c16c09697cb0d1c7) replayed successfully. guest.py is the unchanged capture module from its accepted RC1 package. The new schedules and charges are frozen separately. No earlier operator evidence is needed in the guest.

## Review sequence

Formal receives the pinned kit, archive and operator digest first. Run formal.py per A10 on validated raw inputs before inspecting Engineering scores. Seal the result. Following that independent review, run the following in the outer folder, replacing the uppercase digest arguments with their independently retained values.

```bash
python3 -IB kit/review.py SubNetAutonomy-rc1.zip KIT_SHA256 SubNetAutonomy-Return.tar.gz RETURN_SHA256 new-review
```

Inspect ownership, logs, raw measurements, controls and the sealed independent result alongside the automated comparison. Each score binds all per-world raw records. Federation remains conditional on an eligible Autonomy PASS. It compares the recorded parent and local decisions on the same observations. A13 private release requires independent recovery and tag readback. Keep raw records outside Git.
