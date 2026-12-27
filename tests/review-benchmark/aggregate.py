"""Summarize response status and gate outcomes, without prompt text or raw model replies."""

import collections
import csv
import json
import math
import statistics
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bench


def complete(rows):
    """Only one whole run of one engine on one set gives comparable scores. Returns the set."""
    engines = {r.get("engine") for r in rows}
    if len(engines) != 1 or not engines <= set(bench.MODELS):
        raise ValueError("not one engine")
    engine = engines.pop()
    # Rows of the original set have no label. The case comparison finds a wrong or missing label.
    sets = {r.get("set", "original") for r in rows}
    if len(sets) != 1 or not sets <= set(bench.SETS):
        raise ValueError("not one set")
    name = sets.pop()
    keys = ("i", "stack", "role", "seed")
    if collections.Counter(tuple(r.get(k) for k in keys) for r in rows) != collections.Counter(
        tuple(c[k] for k in keys) for c in bench.cases(engine, name)
    ):
        raise ValueError("cases are missing, repeated or changed")
    for r in rows:
        if r.get("outcome") not in ("pass", "hold", "incomplete") or (r["outcome"] == "incomplete") != bool(
            r.get("error")
        ):
            raise ValueError("invalid outcome")
        if r["outcome"] != "incomplete" or "model" in r:
            if r.get("model") != bench.MODELS[engine]:
                raise ValueError("wrong or missing model")
    return name


def counts(rows):
    n = len(rows)
    done = [r for r in rows if r["outcome"] != "incomplete"]
    issues = sum(r["seed"] for r in rows)
    hit = sum(r["seed"] and r["outcome"] == "hold" for r in done)
    miss = sum(r["seed"] and r["outcome"] == "pass" for r in done)
    false = sum(not r["seed"] and r["outcome"] == "hold" for r in done)
    passed = sum(not r["seed"] and r["outcome"] == "pass" for r in done)
    times = sorted(r["seconds"] for r in rows)
    measured = [r for r in rows if r.get("prompt") is not None and r.get("output") is not None]
    priced = [r["cost"] for r in rows if r.get("cost") is not None]
    obs = collections.Counter(r.get("error") for r in rows if r.get("error"))
    assert hit + passed + miss + false == len(done)
    assert sum(obs.values()) + len(done) == n
    return dict(
        requests=n,
        valid=len(done),
        incomplete=n - len(done),
        correct=hit + passed,
        seeded=issues,
        detected=hit,
        missed=miss,
        unscored_seeds=issues - hit - miss,
        clean=n - issues,
        false_holds=false,
        clean_passed=passed,
        median_s=round(statistics.median(times), 2),
        p95_s=round(times[math.ceil(0.95 * n) - 1], 2),
        measured_usage=len(measured),
        input_tokens=sum(r["prompt"] for r in measured) if measured else None,
        output_tokens=sum(r["output"] for r in measured) if measured else None,
        estimated_list_usd=round(sum(priced), 5) if priced else None,
        errors=" ".join(f"{k}={v}" for k, v in sorted(obs.items())),
    )


def summary(path):
    rows = [json.loads(line) for line in Path(path).read_text().splitlines()]
    name = complete(rows)
    common = [r for r in rows if r["role"] != "privacy"]
    result = []
    for group, select in [
        ("common", common),
        *[(role, [r for r in rows if r["role"] == role]) for role in ["code", "security", "privacy"]],
        *[
            (stack, [r for r in rows if r["stack"] == stack and r["role"] == "code"])
            for stack in ["python", "node", "java", "dotnet"]
        ],
    ]:
        if not select:
            continue
        result.append(dict(run=Path(path).stem, group=group, **counts(select), set=name))
    return result


if __name__ == "__main__":
    result = [item for path in sys.argv[1:] for item in summary(path)]
    out = csv.DictWriter(sys.stdout, fieldnames=list(result[0]))
    out.writeheader()
    out.writerows(result)
