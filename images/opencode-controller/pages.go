package main

import (
	"html/template"
	"log/slog"
	"net/http"
)

const style = `<style>
body{font-family:system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;line-height:1.5}
.msg{white-space:pre-wrap;border-left:3px solid #999;padding:.25rem .75rem;margin:.5rem 0}
.user{border-color:#36c}.state{font-weight:bold}textarea{width:100%;min-height:6rem}
</style>`

var indexPage = template.Must(template.New("index").Parse(`<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenCode sessions</title>` + style + `</head><body>
<h1>OpenCode sessions</h1>
<p>Logged in as {{.Owner}}. Your user key is <code>{{.UserKey}}</code>.</p>
<form method="post" action="/logout"><button>Log out</button></form>
<h2>Your sessions</h2>
{{if .Sessions}}<ul>{{range .Sessions}}
<li><a href="https://{{.Name}}.{{$.Host}}/">{{.Name}}</a>, profile {{.Spec.Profile}}: <span class="state">{{or .Status.Phase "New"}}</span></li>
{{end}}</ul>{{else}}<p>You have no session.</p>{{end}}
<h2>Start a session</h2>
<form method="post" action="/sessions">
{{range $i, $p := .Profiles}}<p><label><input type="radio" name="profile" value="{{$p.Name}}"{{if eq $i 0}} checked{{end}}>
<b>{{$p.Name}}</b>{{with $p.Description}}: {{.}}{{end}}</label></p>{{end}}
<button>Start</button>
</form>
</body></html>`))

var sleepingPage = template.Must(template.New("sleeping").Parse(`<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{.Session.Name}}</title>` + style + `</head><body>
<h1>{{.Session.Name}}</h1>
{{if .Waking}}<p class="state" id="state">The session is waking. This takes about 15 seconds.</p>
{{else}}<p class="state" id="state">The session sleeps. Send a message or answer a prompt to wake it.</p>{{end}}
{{with .Session.Status.Message}}<p>{{.}}</p>{{end}}
{{range .Transcript.Permissions}}
<form method="post" action="/_hub/permission">
<p>OpenCode asks to {{.Action}}{{with .Message}}: {{.}}{{end}}</p>
<input type="hidden" name="permission" value="{{.ID}}"><input type="hidden" name="session" value="{{.SessionID}}">
<button name="decision" value="once">Allow once</button> <button name="decision" value="always">Always allow</button>
<button name="decision" value="reject">Reject</button>
</form>
{{end}}
<form method="post" action="/_hub/message">
<input type="hidden" name="session" value="{{.Target}}">
<textarea name="text" required placeholder="Message"></textarea>
<p><button>Send and wake</button></p>
</form>
<form method="post" action="/_hub/wake"><button>Wake without a message</button></form>
{{range .Transcript.Sessions}}
<h2>{{or .Title .ID}}</h2>
{{range .Messages}}<div class="msg {{.Role}}">{{.Text}}</div>{{end}}
{{end}}
{{if .Waking}}<script>
setInterval(async () => {
  const r = await fetch("/_hub/status", {cache: "no-store"});
  if (!r.ok) return;
  const s = await r.json();
  if (s.phase === "Running" && s.inbox === 0) location.reload();
}, 2000);
</script>{{end}}
</body></html>`))

func render(rw http.ResponseWriter, t *template.Template, data any) {
	rw.Header().Set("Content-Type", "text/html; charset=utf-8")
	rw.Header().Set("Cache-Control", "no-store")
	if err := t.Execute(rw, data); err != nil {
		slog.Error("render", "page", t.Name(), "err", err)
	}
}
