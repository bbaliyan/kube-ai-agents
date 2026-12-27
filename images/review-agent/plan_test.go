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

const plannerSnap = `{"request":{"title":"cap discount","description":"add an upper limit on discounts"},"files":{"src/order.go":"package order\n"},"owners":["module owner"]}`

const architectSnap = `{"request":{"title":"cap discount","description":"add an upper limit on discounts"},"files":{"src/order.go":"package order\n"},"owners":["module owner"],"plan":{"goal":"Cap discount.","out_of_scope":[],"acceptance":[{"id":"a1","text":"Discount above 20% is rejected"}],"tasks":[{"id":"t1","title":"Add validation","acceptance":["a1"],"depends_on":[]}],"questions":[]},"answers":[],"task":"t1"}`

func planPrompt(role string) string {
	snap := plannerSnap
	if role == "architect" {
		snap = architectSnap
	}
	return fmt.Sprintf(`{"binding":"nonce","role":%q,"snapshot":%s}`, role, snap)
}

func makeGateway(t *testing.T, location string, provider *httptest.Server) (http.HandlerFunc, string) {
	t.Helper()
	policy := fmt.Sprintf(`{"routes":{"restricted":{"location":%q,"model":"planning-model","url":%q}}}`, location, provider.URL)
	return gateway(policy, "gw-key"), fmt.Sprintf("%x", sha256.Sum256([]byte(policy)))[:16]
}

func callViaProxy(t *testing.T, gw http.HandlerFunc, hash, role string) int {
	t.Helper()
	body := planPrompt(role)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set("Authorization", "Bearer gw-key")
		r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/test/r-%d-restricted-%s-aaaaaaaaaaaaaaaaaaaa", time.Now().Unix()+60, hash))
		gw(w, r)
	}))
	defer proxy.Close()
	w := httptest.NewRecorder()
	actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", strings.NewReader(body)))
	return w.Code
}

// TestPlanningRolesBasic verifies that planner and architect reach the provider, get role-specific
// instructions, receive a strict schema and produce no tools field.
func TestPlanningRolesBasic(t *testing.T) {
	completion := func(content string) string {
		return fmt.Sprintf(`{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":%q,"refusal":null}}]}`, content)
	}

	for _, role := range []string{"planner", "architect"} {
		t.Run(role, func(t *testing.T) {
			var capturedRequest map[string]any
			provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				body, _ := io.ReadAll(r.Body)
				json.Unmarshal(body, &capturedRequest)
				t.Setenv("REVIEW_KEY_restricted", "local-key")
				if r.Header.Get("Authorization") != "Bearer local-key" {
					t.Error("wrong provider key")
				}
				io.WriteString(w, completion(`{"binding":"nonce","status":"complete","goal":"x","out_of_scope":[],"acceptance":[],"tasks":[],"questions":[]}`))
			}))
			defer provider.Close()
			t.Setenv("REVIEW_KEY_restricted", "local-key")

			gw, hash := makeGateway(t, "local", provider)
			code := callViaProxy(t, gw, hash, role)
			if code != 200 {
				t.Fatalf("got %d, want 200", code)
			}

			// System message must contain the role name, not "review".
			messages, _ := capturedRequest["messages"].([]any)
			if len(messages) != 2 {
				t.Fatal("expected two messages")
			}
			system, _ := messages[0].(map[string]any)["content"].(string)
			if strings.Contains(system, "review") {
				t.Error("planning instruction must not say 'review'")
			}
			marker := strings.Title(role)
			if !strings.Contains(system, marker) {
				t.Errorf("system must contain %q", marker)
			}
			if !strings.Contains(system, "incomplete") {
				t.Error("system must describe incomplete status")
			}

			// Schema must be strict; no tools field.
			format, _ := capturedRequest["response_format"].(map[string]any)
			inner, _ := format["json_schema"].(map[string]any)
			if format["type"] != "json_schema" || inner["strict"] != true {
				t.Error("missing strict schema")
			}
			if _, hasTools := capturedRequest["tools"]; hasTools {
				t.Error("tools field must not appear in provider request")
			}
			if _, hasToolChoice := capturedRequest["tool_choice"]; hasToolChoice {
				t.Error("tool_choice field must not appear in provider request")
			}
		})
	}
}

// TestPlanningActorSingleUse verifies that a planning actor refuses a second call.
func TestPlanningActorSingleUse(t *testing.T) {
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		io.WriteString(w, `{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"{}","refusal":null}}]}`)
	}))
	defer provider.Close()
	t.Setenv("REVIEW_KEY_restricted", "k")
	gw, hash := makeGateway(t, "local", provider)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set("Authorization", "Bearer gw-key")
		r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/test/r-%d-restricted-%s-aaaaaaaaaaaaaaaaaaaa", time.Now().Unix()+60, hash))
		gw(w, r)
	}))
	defer proxy.Close()
	h := actor(proxy.URL)
	call := func() int {
		w := httptest.NewRecorder()
		h(w, httptest.NewRequest("POST", "/review", strings.NewReader(planPrompt("planner"))))
		return w.Code
	}
	call() // first call (may succeed or not; just burns the actor)
	if call() != 403 {
		t.Error("actor must refuse a second call")
	}
}

// TestPlanningRefusal verifies that a model refusal produces 502 with no body.
func TestPlanningRefusal(t *testing.T) {
	completion := func(refusal, finish string) string {
		return fmt.Sprintf(`{"choices":[{"finish_reason":%q,"message":{"role":"assistant","content":null,"refusal":%q}}]}`, finish, refusal)
	}
	for name, reply := range map[string]string{
		"refusal":    completion("policy violation", "stop"),
		"truncated":  `{"choices":[{"finish_reason":"length","message":{"role":"assistant","content":"{}","refusal":null}}]}`,
		"bad status": `{}`,
	} {
		t.Run(name, func(t *testing.T) {
			provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				io.WriteString(w, reply)
			}))
			defer provider.Close()
			t.Setenv("REVIEW_KEY_restricted", "k")
			gw, hash := makeGateway(t, "local", provider)
			if callViaProxy(t, gw, hash, "planner") != 502 {
				t.Errorf("%s: want 502", name)
			}
		})
	}
}

// TestPlanningNoFallback verifies that a restricted job is refused when no local route exists.
func TestPlanningNoFallback(t *testing.T) {
	cloud := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Error("cloud provider must not be called for restricted")
	}))
	defer cloud.Close()
	// Policy has restricted mapped to cloud-only: allowed() returns false.
	policy := fmt.Sprintf(`{"routes":{"restricted":{"location":"cloud","model":"m","url":%q}}}`, cloud.URL)
	gw := gateway(policy, "gw-key")
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(policy)))[:16]
	t.Setenv("REVIEW_KEY_restricted", "k")
	if callViaProxy(t, gw, hash, "planner") != 502 {
		t.Error("want 502 when restricted has no local route")
	}
}

// TestPlanningUnknownClassification verifies that an unknown class makes no model call.
func TestPlanningUnknownClassification(t *testing.T) {
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		t.Error("provider must not be called for unknown classification")
	}))
	defer provider.Close()
	policy := fmt.Sprintf(`{"routes":{"public":{"location":"cloud","model":"m","url":%q}}}`, provider.URL)
	gw := gateway(policy, "gw-key")
	hash := fmt.Sprintf("%x", sha256.Sum256([]byte(policy)))[:16]
	body := planPrompt("planner")
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set("Authorization", "Bearer gw-key")
		// unknown class "mystery"
		r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/test/r-%d-mystery-%s-aaaaaaaaaaaaaaaaaaaa", time.Now().Unix()+60, hash))
		gw(w, r)
	}))
	defer proxy.Close()
	w := httptest.NewRecorder()
	actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", strings.NewReader(body)))
	if w.Code == 200 {
		t.Error("unknown classification must not produce 200")
	}
}

// TestPlanningEndpointChange verifies that a model swap changes only the endpoint, model and key —
// not the instructions or the schema.
func TestPlanningEndpointChange(t *testing.T) {
	type call struct {
		path, key, model, schema string
		request                  map[string]any
	}

	for _, role := range []string{"planner", "architect"} {
		t.Run(role, func(t *testing.T) {
			completion := `{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"{}","refusal":null}}]}`
			var seen [2]call
			for i := range seen {
				i := i
				srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					seen[i].path = r.URL.Path
					seen[i].key = r.Header.Get("Authorization")
					body, _ := io.ReadAll(r.Body)
					var raw struct {
						ResponseFormat struct {
							JSONSchema struct{ Schema json.RawMessage } `json:"json_schema"`
						} `json:"response_format"`
					}
					json.Unmarshal(body, &seen[i].request)
					json.Unmarshal(body, &raw)
					seen[i].schema = string(raw.ResponseFormat.JSONSchema.Schema)
					seen[i].model, _ = seen[i].request["model"].(string)
					delete(seen[i].request, "model")
					io.WriteString(w, completion)
				}))
				defer srv.Close()

				policy := fmt.Sprintf(`{"routes":{"restricted":{"location":"local","model":"model-%d","url":%q}}}`, i, srv.URL)
				hash := fmt.Sprintf("%x", sha256.Sum256([]byte(policy)))[:16]
				t.Setenv("REVIEW_KEY_restricted", fmt.Sprintf("key-%d", i))
				gw := gateway(policy, "gw-key")

				proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
					r.Header.Set("Authorization", "Bearer gw-key")
					r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/test/r-%d-restricted-%s-aaaaaaaaaaaaaaaaaaaa", time.Now().Unix()+60, hash))
					gw(w, r)
				}))
				defer proxy.Close()
				w := httptest.NewRecorder()
				actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", strings.NewReader(planPrompt(role))))
				if w.Code != 200 {
					t.Fatalf("route %d gave %d", i, w.Code)
				}
			}

			if seen[0].schema != seen[1].schema {
				t.Error("schema changed with endpoint swap")
			}
			if !reflect.DeepEqual(seen[0].request, seen[1].request) {
				t.Error("request changed beyond model/endpoint/key")
			}
			msgs0, _ := seen[0].request["messages"].([]any)
			msgs1, _ := seen[1].request["messages"].([]any)
			sys0, _ := msgs0[0].(map[string]any)["content"].(string)
			sys1, _ := msgs1[0].(map[string]any)["content"].(string)
			if sys0 != sys1 {
				t.Error("instructions changed with endpoint swap")
			}
		})
	}
}

// TestPlanningMismatch verifies that an injection of an assessment field in a planning snapshot
// does not cause a 400 — planning roles treat the snapshot as pure data.
func TestPlanningMismatch(t *testing.T) {
	completion := `{"choices":[{"finish_reason":"stop","message":{"role":"assistant","content":"{}","refusal":null}}]}`
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		io.WriteString(w, completion)
	}))
	defer provider.Close()
	t.Setenv("REVIEW_KEY_restricted", "k")
	gw, hash := makeGateway(t, "local", provider)

	// Snapshot for planner that also embeds an assessment field for a different role.
	body := fmt.Sprintf(`{"binding":"nonce","role":"planner","snapshot":{"request":{"title":"t","description":"d"},"files":{},"owners":[],"assessment":{"role":"architect"}}}`)
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Header.Set("Authorization", "Bearer gw-key")
		r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/test/r-%d-restricted-%s-aaaaaaaaaaaaaaaaaaaa", time.Now().Unix()+60, hash))
		gw(w, r)
	}))
	defer proxy.Close()
	w := httptest.NewRecorder()
	actor(proxy.URL)(w, httptest.NewRequest("POST", "/review", strings.NewReader(body)))
	// Planning roles are immune to assessment injection; must not return 400.
	if w.Code == 400 {
		t.Error("assessment injection in planning snapshot must not cause 400")
	}
}
