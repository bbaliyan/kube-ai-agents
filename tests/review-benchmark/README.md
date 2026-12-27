# Review benchmark

It runs 24 synthetic review cases through the real `review-agent` actor and gateway. A loopback adapter is the
model route. The 20 public cases go to each model. The 4 restricted privacy cases go to the local model only.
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

`aggregate.py` accepts only a whole run of one model: 20 cases for `claude`, 24 for `glm`.

Keep the result files out of the repository. A prebuilt binary does not follow source changes, so build it again
after you change Go code.

## Compare with earlier runs

The fixtures, their order and the Python validators are fixed. The prompts and the response schema come from the
Go code that you run. Thus a change in scores can come from the prompt, the schema or the model.
