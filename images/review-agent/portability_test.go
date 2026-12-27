package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
	"time"
)

type providerCall struct {
	path, key, model, schema string
	request                  map[string]any
}

// Only the policy and the key differ between two routes. This shows protocol conformance, not the quality of a model.
func TestModelSwapNeedsOnlyConfiguration(t *testing.T) {
	const answer = `{"binding":"nonce","coverage":[],"findings":[]}`
	const completion = `{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":%q,"refusal":%s}}]}`
	success := fmt.Sprintf(completion, answer, "null")

	for _, test := range []struct{ role, class, location, otherClass string }{
		{"code", "public", "cloud", "internal"},
		{"security", "public", "cloud", "internal"},
		{"privacy", "restricted", "local", "public"},
	} {
		t.Run(test.role, func(t *testing.T) {
			var calls [2][]providerCall
			var routes [2]route
			status, reply := 200, success
			for i := range routes {
				server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					call := providerCall{path: r.URL.Path, key: r.Header.Get("Authorization")}
					body, _ := io.ReadAll(r.Body)
					// The raw schema keeps the property order, which a map loses.
					var raw struct {
						ResponseFormat struct {
							JSONSchema struct{ Schema json.RawMessage } `json:"json_schema"`
						} `json:"response_format"`
					}
					if json.Unmarshal(body, &call.request) != nil || json.Unmarshal(body, &raw) != nil {
						t.Error("invalid provider request")
					}
					call.schema = string(raw.ResponseFormat.JSONSchema.Schema)
					call.model, _ = call.request["model"].(string)
					delete(call.request, "model")
					calls[i] = append(calls[i], call)
					w.WriteHeader(status)
					io.WriteString(w, reply)
				}))
				defer server.Close()
				routes[i] = route{URL: fmt.Sprintf("%s/base-%d", server.URL, i), Model: fmt.Sprintf("model-%d", i), Location: test.location}
			}

			// The unselected endpoint serves another class, so a fallback would have a place to go.
			policyFor := func(selected int) string {
				other := routes[1-selected]
				other.Location = "cloud"
				policy, err := json.Marshal(map[string]any{"routes": map[string]route{test.class: routes[selected], test.otherClass: other}})
				if err != nil {
					t.Fatal(err)
				}
				return string(policy)
			}
			p := assessmentPrompt(test.role)
			input := fmt.Sprintf(`{"binding":"nonce","role":%q,"snapshot":%s}`, test.role, p.Snapshot)
			send := func(selected int, subjectPolicy string) *httptest.ResponseRecorder {
				calls = [2][]providerCall{}
				t.Setenv("REVIEW_KEY_"+test.class, fmt.Sprintf("key-%d", selected))
				review := gateway(policyFor(selected), "key")
				proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					r.Header.Set("Authorization", "Bearer key")
					r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/shop/r-%d-%s-%s-%s", time.Now().Unix()+60, test.class,
						fmt.Sprintf("%x", sha256.Sum256([]byte(subjectPolicy)))[:16], strings.Repeat("a", 20)))
					review(w, r)
				}))
				defer proxy.Close()
				w := httptest.NewRecorder()
				actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", strings.NewReader(input)))
				return w
			}

			var seen [2]providerCall
			for i := range routes {
				status, reply = 200, success
				if w := send(i, policyFor(i)); w.Code != 200 || w.Body.String() != answer {
					t.Fatalf("route %d gave %d", i, w.Code)
				}
				if len(calls[i]) != 1 || len(calls[1-i]) != 0 {
					t.Fatalf("route %d: wrong endpoint", i)
				}
				seen[i] = calls[i][0]
				if seen[i].model != routes[i].Model || seen[i].key != fmt.Sprintf("Bearer key-%d", i) ||
					seen[i].path != fmt.Sprintf("/base-%d/chat/completions", i) {
					t.Errorf("route %d: wrong model, key or path", i)
				}

				for name, failure := range map[string]struct {
					status int
					reply  string
				}{
					"unsupported schema": {400, `{"error":{"message":"response_format"}}`},
					"refusal":            {200, fmt.Sprintf(completion, answer, `"no"`)},
				} {
					status, reply = failure.status, failure.reply
					if w := send(i, policyFor(i)); w.Code != 502 || w.Body.Len() != 0 || len(calls[i]) != 1 || len(calls[1-i]) != 0 {
						t.Errorf("route %d: %s gave %d after %d and %d calls", i, name, w.Code, len(calls[i]), len(calls[1-i]))
					}
				}

				status, reply = 200, success
				if w := send(i, policyFor(1-i)); w.Code != 502 || len(calls[0])+len(calls[1]) != 0 {
					t.Errorf("route %d accepted an actor of another policy", i)
				}
			}

			if !reflect.DeepEqual(seen[0].request, seen[1].request) || seen[0].schema != seen[1].schema {
				t.Error("the swap changed more than the model, endpoint and key")
			}
			system, err := instructionsFor(p)
			if err != nil {
				t.Fatal(err)
			}
			want := []any{map[string]any{"role": "system", "content": system}, map[string]any{"role": "user", "content": input}}
			if !reflect.DeepEqual(seen[0].request["messages"], want) {
				t.Error("wrong role instructions or input")
			}
			format, _ := seen[0].request["response_format"].(map[string]any)
			inner, _ := format["json_schema"].(map[string]any)
			if _, schema := schemaFor(t, test.role); inner["strict"] != true || !reflect.DeepEqual(inner["schema"], schema) {
				t.Error("wrong response schema")
			}
		})
	}
}
