package main

import (
	"bytes"
	"context"
	"io"
	"net/http"
	"regexp"
	"strconv"
	"time"

	ateapi "go.ate.dev/substrate/api/ateapi/v1"
)

var reviewPath = regexp.MustCompile(`^/(r-([0-9]{10})-(public|internal|restricted)-[0-9a-f]{16}-[0-9a-f]{20})$`)

// Only the review runner namespace reaches this port. The gate supplies its
// own atespace, path and router identity. A review never opens a web task.
func (g *taskGate) review(w http.ResponseWriter, r *http.Request) {
	m := reviewPath.FindStringSubmatch(r.RequestURI)
	uid := r.Header.Get("X-Review-UID")
	if m == nil || r.Method != "POST" || uid == "" {
		w.WriteHeader(403)
		return
	}
	expiry, _ := strconv.ParseInt(m[2], 10, 64)
	ctx, cancel := context.WithDeadline(r.Context(), time.Unix(expiry, 0))
	defer cancel()
	if ctx.Err() != nil || expiry > time.Now().Unix()+300 {
		w.WriteHeader(403)
		return
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, 512<<10))
	if err != nil {
		w.WriteHeader(413)
		return
	}
	a, err := g.ate.GetActor(ctx, &ateapi.GetActorRequest{Actor: &ateapi.ObjectRef{Atespace: g.atespace, Name: m[1]}})
	if err != nil || a.GetMetadata().GetUid() != uid || a.GetStatus().GetState() != ateapi.ActorState_ACTOR_STATE_SUSPENDED {
		w.WriteHeader(403)
		return
	}
	out, err := http.NewRequestWithContext(ctx, "POST", "https://"+g.routerAddr+"/review", bytes.NewReader(body))
	if err != nil {
		w.WriteHeader(500)
		return
	}
	out.Header.Set("Ate-Target-Actor", g.atespace+"/"+m[1])
	out.Header.Set("Content-Type", "application/json")
	resp, err := g.reviewRouter.RoundTrip(out)
	if err != nil {
		w.WriteHeader(502)
		return
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		w.WriteHeader(502)
		return
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, (64<<10)+1))
	if err != nil || len(data) > 64<<10 || ctx.Err() != nil {
		w.WriteHeader(502)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.Write(data)
}
