package main

import (
	"net/http"
	"net/url"
	"regexp"
	"strings"
)

// The requests of the UI that a session needs. Everything else gets a 404. Keep these out: /api/plugin/gui (the actor
// supplies code for the UI), /api/experimental/client-mcp (the actor calls tools in the browser), and the browser
// tunnel, machine, pairing, credential, artifact and terminal paths.
var apiRequests = compileRequests([][2]string{
	{"GET", `info|event|config|location|project|agent|command|model|provider|integration|plugin|form|mcp|skill|reference`},
	{"GET", `vcs(/(base|status|diff))?|permission/(request|saved)|fs/(list|find)|fs/read/.+|experimental/(flag|job)`},
	{"POST", `experimental/fs/write`}, // the UI stores an attached text file before it sends the prompt
	{"GET POST", `session`},
	{"GET", `session/active`},
	{"GET PATCH DELETE", `session/{ses}`},
	{"GET", `session/{ses}/(message(/{id})?|inbox|context|diff|permission(/{id})?|form(/{id})?)`},
	{"PATCH DELETE", `session/{ses}/inbox/{id}`},
	{"DELETE", `session/{ses}/form/{id}`},
	{"POST", `session/{ses}/(prompt|view|interrupt|model|agent|compact|command|(permission|form)/{id}/reply)`},
})

// The requests that an open tab repeats on its own. They do not wake a suspended actor.
var backgroundRequests = map[string]bool{
	"/api/event": true, "/api/info": true, "/api/config": true, "/api/session/active": true, "/api/session": true,
}

type apiRequest struct {
	methods []string
	path    *regexp.Regexp
}

func compileRequests(table [][2]string) (list []apiRequest) {
	names := strings.NewReplacer("{ses}", `ses_[A-Za-z0-9]+`, "{id}", `[A-Za-z0-9_-]+`)
	for _, row := range table {
		list = append(list, apiRequest{strings.Fields(row[0]), regexp.MustCompile(`^/api/(` + names.Replace(row[1]) + `)$`)})
	}
	return list
}

func allowedAPI(method, rawPath string) bool {
	if !plainPath(rawPath) {
		return false
	}
	for _, a := range apiRequests {
		for _, m := range a.methods {
			if m == method && a.path.MatchString(rawPath) {
				return true
			}
		}
	}
	return false
}

// rawPath is the path as the client sent it. r.URL.Path is decoded, so OpenCode could read another path than the gate.
func rawPath(r *http.Request) string {
	p, _, _ := strings.Cut(r.RequestURI, "?")
	return p
}

// plainPath refuses a path that a server could read as another one: a segment that is empty or dots, or an encoded
// slash, backslash or control character.
func plainPath(raw string) bool {
	if !strings.HasPrefix(raw, "/") {
		return false
	}
	for _, segment := range strings.Split(raw[1:], "/") {
		s, err := url.PathUnescape(segment)
		if err != nil || s == "" || s == "." || s == ".." || strings.ContainsAny(s, `/\`) ||
			strings.ContainsFunc(s, func(c rune) bool { return c < ' ' || c == 0x7f }) {
			return false
		}
	}
	return true
}
