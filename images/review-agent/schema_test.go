package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"reflect"
	"regexp"
	"strings"
	"testing"
	"time"
)

func assessmentPrompt(role string) prompt {
	return prompt{Role: role, Binding: "nonce", Snapshot: []byte(fmt.Sprintf(
		`{"intent":"synthetic-seed","response_format":{"type":"text"},"assessment":{"role":%q,"schema":{"enum":["synthetic-seed"]}}}`, role))}
}

func schemaFor(t *testing.T, role string) (string, map[string]any) {
	t.Helper()
	format, err := responseFormat(assessmentPrompt(role))
	if err != nil {
		t.Fatal(err)
	}
	data, err := json.Marshal(format)
	if err != nil {
		t.Fatal(err)
	}
	var decoded struct {
		Type       string
		JSONSchema struct {
			Name   string
			Strict bool
			Schema map[string]any
		} `json:"json_schema"`
	}
	if err := json.Unmarshal(data, &decoded); err != nil {
		t.Fatal(err)
	}
	if decoded.Type != "json_schema" || !decoded.JSONSchema.Strict || decoded.JSONSchema.Name != role+"_review" {
		t.Fatalf("wrong envelope: %s", data)
	}
	return string(data), decoded.JSONSchema.Schema
}

// matches implements the keywords the schemas use and fails on any other keyword.
func matches(t *testing.T, schema map[string]any, value any) bool {
	t.Helper()
	for key := range schema {
		if !strings.Contains(" type properties required additionalProperties items enum anyOf ", " "+key+" ") {
			t.Fatalf("keyword %q is outside the portable strict subset", key)
		}
	}
	if options, ok := schema["anyOf"].([]any); ok {
		for _, option := range options {
			if matches(t, option.(map[string]any), value) {
				return true
			}
		}
		return false
	}
	switch schema["type"] {
	case "object":
		object, ok := value.(map[string]any)
		properties, required := schema["properties"].(map[string]any), schema["required"].([]any)
		if schema["additionalProperties"] != false || len(required) != len(properties) {
			t.Fatal("object is not strict")
		}
		if !ok || len(object) != len(properties) {
			return false
		}
		for _, name := range required {
			field, present := object[name.(string)]
			if !present || !matches(t, properties[name.(string)].(map[string]any), field) {
				return false
			}
		}
		return true
	case "array":
		items, ok := value.([]any)
		for _, item := range items {
			ok = ok && matches(t, schema["items"].(map[string]any), item)
		}
		return ok
	case "integer":
		number, ok := value.(float64)
		return ok && number == float64(int64(number))
	case "string":
		text, ok := value.(string)
		if choices, limited := schema["enum"].([]any); ok && limited {
			for _, choice := range choices {
				if choice == text {
					return true
				}
			}
			return false
		}
		return ok
	}
	t.Fatalf("unexpected type %v", schema["type"])
	return false
}

func TestDistinctBranchKeys(t *testing.T) {
	for _, role := range []string{"code", "privacy"} {
		data, _ := schemaFor(t, role)
		branches := strings.Split(data, `"anyOf":[`)
		if len(branches) != 2 {
			t.Fatalf("%s: missing finding alternatives", role)
		}
		keys := map[string]bool{}
		for _, item := range strings.Split(branches[1], `"properties":{"`)[1:] {
			key, _, _ := strings.Cut(item, `"`)
			if keys[key] {
				t.Errorf("%s: repeated first property %q", role, key)
			}
			keys[key] = true
		}
		if len(keys) < 2 {
			t.Errorf("%s: expected distinct alternatives", role)
		}
	}
}

// An example in another key order can steer a schema-bound model into the wrong alternative.
func TestInstructionExamplesFollowSchemaOrder(t *testing.T) {
	key := regexp.MustCompile(`"(\w+)":`)
	property := regexp.MustCompile(`"(\w+)":\{`)
	keys := func(pattern *regexp.Regexp, text string) (names string) {
		for _, match := range pattern.FindAllStringSubmatch(text, -1) {
			names += " " + match[1]
		}
		return names
	}
	for role, findings := range map[string]string{"code": codeFindings, "security": securityFindings, "privacy": privacyFindings} {
		orders := map[string]bool{}
		for _, branch := range strings.Split(findings, `"properties":`)[1:] {
			orders[keys(property, branch)] = false
		}
		var schema map[string]any
		if err := json.Unmarshal([]byte(findings), &schema); err != nil {
			t.Fatal(err)
		}
		system, err := instructionsFor(assessmentPrompt(role))
		if err != nil {
			t.Fatal(err)
		}
		for _, line := range strings.Split(system, "\n") {
			if !strings.HasPrefix(line, "{") {
				continue
			}
			var example any
			if err := json.Unmarshal([]byte(line), &example); err != nil || !matches(t, schema, example) {
				t.Errorf("%s: invalid example %s", role, line)
			}
			order := keys(key, line)
			if _, ok := orders[order]; !ok {
				t.Errorf("%s: example has another key order: %s", role, line)
			}
			orders[order] = true
		}
		for order, shown := range orders {
			if !shown {
				t.Errorf("%s: no example with keys%s", role, order)
			}
		}
	}
}

func TestSchemaShapes(t *testing.T) {
	cases := map[string]struct{ accept, reject []string }{
		"code": {
			[]string{
				``,
				`{"rule":"R","path":"p","observation":"ok"}`,
				`{"rule":"R","path":"p","observation":"incomplete"}`,
				`{"rule":"R","path":"p","observation":"boundary","line":3}`,
				`{"rule":"R","path":"p","observation":"wrong_result","line":3,"actual":"null"}`,
			},
			[]string{
				`{"rule":"R","path":"p","observation":"ok","line":3}`,
				`{"rule":"R","path":"p","observation":"boundary"}`,
				`{"rule":"R","path":"p","observation":"wrong_result","line":3}`,
				`{"rule":"R","path":"p","observation":"wrong_result","line":3,"actual":null}`,
				`{"rule":"R","path":"p","observation":"boundary","line":"3"}`,
				`{"rule":"R","path":"p","observation":"ok","test_status":"passed"}`,
			},
		},
		"security": {
			[]string{
				``,
				`{"control":"isolation","rule":"R","evidence":3,"test":103,"decision":"supported"}`,
				`{"control":"isolation","rule":"R","evidence":3,"test":103,"decision":"human"}`,
			},
			[]string{
				`{"control":"scanner","rule":"R","evidence":3,"test":103,"decision":"supported"}`,
				`{"control":"isolation","rule":"R","evidence":3,"decision":"supported"}`,
				`{"control":"isolation","rule":"R","evidence":3,"test":103,"decision":"waived"}`,
				`{"control":"isolation","rule":"R","evidence":3,"test":103,"decision":"human","reason":"x"}`,
			},
		},
		"privacy": {
			[]string{
				``,
				`{"flow":1,"decision":"clear"},{"inventory":"complete"}`,
				`{"flow":1,"decision":"owner"},{"inventory":"unlisted"}`,
			},
			[]string{
				`{"flow":1,"decision":"approved"}`,
				`{"flow":1,"decision":"clear","inventory":"complete"}`,
				`{"inventory":"unknown"}`,
			},
		},
	}
	for role, items := range cases {
		_, schema := schemaFor(t, role)
		check := func(answer string, want bool) {
			t.Helper()
			var value any
			if err := json.Unmarshal([]byte(answer), &value); err != nil {
				t.Fatal(err)
			}
			if matches(t, schema, value) != want {
				t.Errorf("%s: want match %v for %s", role, want, answer)
			}
		}
		for _, item := range items.accept {
			check(`{"binding":"nonce","coverage":["p"],"findings":[`+item+`]}`, true)
		}
		for _, item := range items.reject {
			check(`{"binding":"nonce","coverage":["p"],"findings":[`+item+`]}`, false)
		}
		check(`{"binding":"nonce","findings":[]}`, false)
		check(`{"binding":"nonce","coverage":[],"findings":[],"status":"pass"}`, false)
	}
}

func TestSchemaChoicesAppearInInstructions(t *testing.T) {
	var walk func(role, system string, node any)
	walk = func(role, system string, node any) {
		switch node := node.(type) {
		case map[string]any:
			if choices, ok := node["enum"].([]any); ok {
				for _, choice := range choices {
					if !strings.Contains(system, choice.(string)) {
						t.Errorf("%s instructions omit %v", role, choice)
					}
				}
			}
			for _, child := range node {
				walk(role, system, child)
			}
		case []any:
			for _, child := range node {
				walk(role, system, child)
			}
		}
	}
	for _, role := range []string{"code", "security", "privacy"} {
		system, err := instructionsFor(assessmentPrompt(role))
		if err != nil {
			t.Fatal(err)
		}
		data, schema := schemaFor(t, role)
		if strings.Contains(data, "synthetic-seed") {
			t.Error("snapshot text reached the schema")
		}
		walk(role, system, schema)
	}
}

func TestResponseFormatInput(t *testing.T) {
	format, err := responseFormat(prompt{Role: "code", Snapshot: []byte(`{"intent":"x"}`)})
	if format != nil || err != nil {
		t.Error("a generic review must have no schema")
	}
	for _, snapshot := range []string{`null`, `[]`, `{`, `{"assessment":null}`, `{"assessment":{}}`, `{"assessment":{"role":"privacy"}}`} {
		if format, err := responseFormat(prompt{Role: "code", Snapshot: []byte(snapshot)}); format != nil || err == nil {
			t.Errorf("accepted %s", snapshot)
		}
	}
	if _, err := responseFormat(assessmentPrompt("other")); err == nil {
		t.Error("accepted an unknown role")
	}
}

func TestGatewayOwnsSchema(t *testing.T) {
	var requests []map[string]any
	status, reply := 200, ""
	provider := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var request map[string]any
		if json.NewDecoder(r.Body).Decode(&request) != nil || r.URL.Path != "/v1/chat/completions" {
			t.Error("wrong provider request")
		}
		requests = append(requests, request)
		w.WriteHeader(status)
		io.WriteString(w, reply)
	}))
	defer provider.Close()
	policy := func(location string) string {
		return fmt.Sprintf(`{"routes":{"restricted":{"location":%q,"model":"private","url":%q}}}`, location, provider.URL+"/v1")
	}
	send := func(policy, body string) *httptest.ResponseRecorder {
		r := httptest.NewRequest("POST", "/v1/review", strings.NewReader(body))
		r.Header.Set("Authorization", "Bearer key")
		fingerprint := fmt.Sprintf("%x", sha256.Sum256([]byte(policy)))[:16]
		r.Header.Set("X-Review-Actor", fmt.Sprintf("actor/shop/r-%d-restricted-%s-aaaaaaaaaaaaaaaaaaaa", time.Now().Unix()+60, fingerprint))
		w := httptest.NewRecorder()
		gateway(policy, "key")(w, r)
		return w
	}
	conversation := func(user string) string {
		body, _ := json.Marshal([]message{{"system", "s"}, {"user", user}})
		return string(body)
	}
	user := func(role, snapshot string) string {
		return fmt.Sprintf(`{"binding":"nonce","role":%q,"snapshot":%s}`, role, snapshot)
	}
	completion := func(finish, fields string) string {
		return fmt.Sprintf(`{"choices":[{"finish_reason":%q,"message":{"role":"assistant",%s}}]}`, finish, fields)
	}
	local := policy("local")

	for _, role := range []string{"code", "security", "privacy"} {
		p := assessmentPrompt(role)
		body := conversation(user(role, string(p.Snapshot)))
		_, want := schemaFor(t, role)

		requests, status, reply = nil, 200, completion("stop", `"content":"{}","refusal":null`)
		if w := send(local, body); w.Code != 200 || w.Body.String() != "{}" || len(requests) != 1 {
			t.Fatalf("%s: review failed with %d", role, w.Code)
		}
		format, _ := requests[0]["response_format"].(map[string]any)
		inner, _ := format["json_schema"].(map[string]any)
		if format["type"] != "json_schema" || inner["strict"] != true || !reflect.DeepEqual(inner["schema"], want) {
			t.Errorf("%s: wrong response format", role)
		}
		if len(requests[0]) != 6 || requests[0]["store"] != false {
			t.Errorf("%s: unexpected provider fields", role)
		}

		for name, failure := range map[string]struct {
			status int
			reply  string
		}{
			"unsupported schema": {400, `{"error":{"message":"response_format"}}`},
			"refusal":            {200, completion("stop", `"content":null,"refusal":"no"`)},
			"empty refusal":      {200, completion("stop", `"content":"{}","refusal":""`)},
			"refusal with JSON":  {200, completion("stop", `"content":"{}","refusal":"no"`)},
			"content filter":     {200, completion("content_filter", `"content":"{}"`)},
			"truncated":          {200, completion("length", `"content":"{}"`)},
			"Markdown":           {200, completion("stop", "\"content\":\"```json\\n{}\\n```\"")},
			"partial JSON":       {200, completion("stop", `"content":"{"`)},
			"missing content":    {200, completion("stop", `"refusal":null`)},
		} {
			requests, status, reply = nil, failure.status, failure.reply
			if w := send(local, body); w.Code != 502 || w.Body.Len() != 0 || len(requests) != 1 {
				t.Errorf("%s: %s gave %d after %d calls", role, name, w.Code, len(requests))
			}
		}
	}

	requests, status, reply = nil, 200, completion("stop", `"content":"{}"`)
	if send(local, conversation(user("code", `{"intent":"x"}`))).Code != 200 || len(requests) != 1 {
		t.Fatal("generic review failed")
	}
	if _, ok := requests[0]["response_format"]; ok {
		t.Error("generic review has a schema")
	}

	requests = nil
	snapshot := string(assessmentPrompt("privacy").Snapshot)
	valid := conversation(user("privacy", snapshot))
	for name, body := range map[string]string{
		"plain text":    conversation("review this"),
		"unknown role":  conversation(user("other", `{"intent":"x"}`)),
		"role mismatch": conversation(user("code", snapshot)),
		"actor schema":  conversation(strings.Replace(user("privacy", snapshot), "{", `{"response_format":{},`, 1)),
		"message field": strings.Replace(valid, `{"role"`, `{"response_format":{},"role"`, 1),
	} {
		if code := send(local, body).Code; code != 400 {
			t.Errorf("%s gave %d", name, code)
		}
	}
	if send(policy("cloud"), valid).Code != 403 {
		t.Error("restricted review used a cloud route")
	}
	if len(requests) != 0 {
		t.Error("refused request reached the provider")
	}
}
