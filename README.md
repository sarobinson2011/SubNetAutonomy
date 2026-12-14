# SubNetAutonomy v0.1.0

Four concurrent queue experiments share one disposable Ubuntu VM. From independent measured baselines, the controller predicts recovery for 24 bursts under three batch sizes. It records one strategy across all workloads and one per world before the live validation trials.

The policy minimises the largest avoidable loss in clearance time plus a fixed, synthetic time penalty. It operates only on the test workload. The process hierarchy shares a kernel and loopback namespace. No external service is controlled.

## Recover the qualified RC1 package

Run from the repository root with Python 3.12 on Linux.

```bash
set -eu
umask 077
python3 -IB build.py SubNetAutonomy-rc1.zip
echo 'defc6559f55c2671d794aff812c53fb4734cbf73773a5d3dcd876f917c4b80b0  SubNetAutonomy-rc1.zip' | sha256sum -c -
(cd kit && sha256sum --strict --quiet -c ../kit-manifest.txt)
```

See kit/ANCHOR.md for the frozen contract and kit/README.md for fresh deployment and verification. Use a separate empty directory to extract the built ZIP into kit/ for execution. Raw returns and operator logs remain outside source control.

## Private qualification · 14 December 2026

The first eligible Ubuntu run matched 24 of 24 strategy predictions. All 72 median recovery estimates fell within 20% of measured values. The single fixed choice was batch three. The precommitted local choices were two, three, four and four. Replaying both policies against the same measurements reduced maximum regret from 127.705 ms to zero across this set, including synthetic charges.

Two earlier local rehearsals produced different ranking accuracy. The qualified result covers this one controlled VM experiment. Independent hosts, future accuracy and production savings remain untested.

Return SHA-256 `78c2731a73d04c9df3c5f012488a9b16661c649f126cba0e78bd1e24a3c2c57b`

Sealed score SHA-256 `5f3f792d58476fe8dfa684a02c64cf3989f848cbaf07cfdcbcac2c209ad23184`
