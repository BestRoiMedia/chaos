# chaos

Deterministic seeded/shrunk gameplay simulation & device testing runner for AI agents.

## Quick Start
```sh
python3 chaos.py selftest
python3 chaos.py doctor
```

## License
MIT License (see `LICENSE`).

## Verified Tool Outputs

All outputs below were generated locally using synthetic/procedural inputs ($0 paid API calls). Browse interactive galleries at [bestroi.media/open-source](https://bestroi.media/open-source).

### `chaos` — 2 BUGS FOUND & SHRUNK · 50 runs, 10,876 steps in 1.0s · 399 cells covered

```sh
python3 chaos/chaos.py run ./chaos.json --runs 50 --seed 1 --out ./out
```

<details>
<summary>Actual CLI JSON verdict</summary>

```json
{
  "tool": "chaos",
  "result": "FAIL",
  "problems": [
    {
      "level": "FAIL",
      "check": "CRASH",
      "detail": "exception: driver exited mid-reply: Swift/ContiguousArrayBuffer.swift:692: Fatal error: Index out of range",
      "hint": "python3 chaos/chaos.py replay out/repro_5fc1d4f5.json --config ./chaos.json  (22 steps, hit 16x)"
    },
    {
      "level": "FAIL",
      "check": "VIOLATION",
      "detail": "corner: stood in the corner",
      "hint": "python3 chaos/chaos.py replay out/repro_bdac9cfd.json --config ./chaos.json  (11 steps, hit 16x)"
    }
  ],
  "metrics": { "runs": 50, "steps": 10876, "bugs": 2, "coverage": { "cell": 399 }, "seconds": 1.0, "seed": 1 }
}
```

</details>
