package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"
)

// Opt-in: tests/review-benchmark/bench.py runs one synthetic case in each process.
// The prompt comes on stdin. Only the exit status goes back.
func TestBenchmarkCase(t *testing.T) {
	upstream := os.Getenv("REVIEW_BENCHMARK_UPSTREAM")
	if upstream == "" {
		t.Skip("run by tests/review-benchmark/bench.py")
	}
	class := os.Getenv("REVIEW_BENCHMARK_CLASS")
	policy, err := json.Marshal(map[string]any{"routes": map[string]route{
		class: {URL: upstream, Model: "benchmark", Location: os.Getenv("REVIEW_BENCHMARK_LOCATION")},
	}})
	if err != nil {
		t.Fatal(err)
	}
	review := gateway(string(policy), "key")
	subject := fmt.Sprintf("actor/benchmark/r-%010d-%s-%s-%s", time.Now().Unix()+121, class,
		fmt.Sprintf("%x", sha256.Sum256(policy))[:16], strings.Repeat("a", 20))
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set("Authorization", "Bearer key")
		r.Header.Set("X-Review-Actor", subject)
		review(w, r)
	}))
	defer proxy.Close()
	w := httptest.NewRecorder()
	actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", os.Stdin))
	if w.Code != 200 {
		t.Fatal("refused")
	}
}
