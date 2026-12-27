# Review benchmark

It runs synthetic review cases through the real `review-agent` actor and gateway. A loopback adapter is the
model route. Public cases go to each model. Restricted privacy cases go to the local model only.

| Set | Cases | Public | Privacy | Use |
| --- | --- | --- | --- | --- |
| `original` (default) | 24 | 20 | 4 | Compare with earlier runs |
| `fresh` | 22 | 16 | 6 | Test on realistic patches that did not shape the prompts |

Each `fresh` pair in [fresh.py](fresh.py) has a clean and a seeded patch with the same intent and records.
A correct review passes the clean patch and holds the seeded patch.

Each call has a deadline of 120 seconds. The output holds scores and usage, never prompts or replies.

`claude` uses your Claude Code sign-in and can use subscription allowance or cost money. `glm` uses an Ollama
server on a loopback port that has `glm-4.7-flash:q4_K_M`.

Run all commands from the repository root.

## Test without a model

1. If Go 1.27 is installed, skip to step 3.
2. Build the test binary with Docker, and name it in `REVIEW_TEST_BINARY`:

   ```sh
   out=$(mktemp -d)
   docker run --rm -v "$PWD/images/review-agent:/src:ro" -v "$out:/out" -w /src \
     -e CGO_ENABLED=0 -e GOOS="$(uname -s | tr A-Z a-z)" -e GOARCH="$(uname -m | sed 's/x86_64/amd64/;s/aarch64/arm64/')" \
     golang:1.27.4-alpine3.23 go test -c -o /out/review.test .
   export REVIEW_TEST_BINARY="$out/review.test"
   ```

3. Run `python3 -B -m unittest discover -s tests/review-benchmark`.

`make` does not run these tests.

## Run a model

```sh
python3 -IB tests/review-benchmark/bench.py claude > claude.jsonl
GLM_PORT=11434 python3 -IB tests/review-benchmark/bench.py glm > glm.jsonl
python3 -B tests/review-benchmark/aggregate.py claude.jsonl glm.jsonl > scores.csv
```

To run the `fresh` set, add its name and use new result files:

```sh
python3 -IB tests/review-benchmark/bench.py claude fresh > claude-fresh.jsonl
GLM_PORT=11434 python3 -IB tests/review-benchmark/bench.py glm fresh > glm-fresh.jsonl
python3 -B tests/review-benchmark/aggregate.py claude-fresh.jsonl glm-fresh.jsonl > scores-fresh.csv
```

Each file must hold one whole run of one model on one set. `aggregate.py` refuses a file with mixed, missing,
repeated or mislabelled cases. It scores each file separately and names the set in the last column.

A score counts the gate outcome only. A hold for the wrong reason on a seeded case counts as detected.

Keep the result files out of the repository. A prebuilt binary does not follow source changes, so build it again
after you change Go code.

## Compare with earlier runs

The original fixtures, their order and the Python validators are fixed. The prompts and the response schema come from the
Go code that you run. Thus a change in scores can come from the prompt, the schema or the model.

Report the two sets separately. Do not tune a prompt on the `fresh` set. After you do, it no longer shows how
the prompt works on new changes, so add a new set.
