package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"regexp"
	"sync"
	"time"

	apierrors "k8s.io/apimachinery/pkg/api/errors"
	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/apis/meta/v1/unstructured"
	"k8s.io/apimachinery/pkg/runtime/schema"
	"k8s.io/apimachinery/pkg/watch"
	"k8s.io/client-go/dynamic"
)

var agentTasks = schema.GroupVersionResource{Group: "bbaliyan.github.io", Version: "v1alpha1", Resource: "agenttasks"}

const (
	// The watch closes a task at once. It can also hang without an error, so every relist seconds it ends and a new
	// list proves that the API server still answers.
	relist = 5 * time.Second
	// maxAge is how old that proof may be. Past it a deleted record could still look open, so every task is refused.
	maxAge = 15 * time.Second
)

var (
	errNoTask = errors.New("no open task")
	errStale  = errors.New("the task records are not up to date")

	taskID     = regexp.MustCompile(`^t[0-9a-f]{12}$`)
	baseCommit = regexp.MustCompile(`^[0-9a-f]{40}$`)
)

type task struct {
	id, user, actor, actorUID string
	expires                   time.Time
}

// taskRecords is the local copy of the AgentTasks of one namespace.
type taskRecords struct {
	api dynamic.ResourceInterface
	now func() time.Time

	mu     sync.RWMutex
	tasks  map[string]task
	proven time.Time
}

func newTaskRecords(api dynamic.ResourceInterface) *taskRecords {
	return &taskRecords{api: api, now: time.Now, tasks: map[string]task{}}
}

func (r *taskRecords) fresh() bool {
	r.mu.RLock()
	defer r.mu.RUnlock()
	return r.now().Sub(r.proven) <= maxAge
}

// find returns the task when its record exists and has not expired.
func (r *taskRecords) find(id string) (task, error) {
	r.mu.RLock()
	defer r.mu.RUnlock()
	now := r.now()
	if now.Sub(r.proven) > maxAge {
		return task{}, errStale
	}
	t, ok := r.tasks[id]
	if !ok || !now.Before(t.expires) {
		return task{}, errNoTask
	}
	return t, nil
}

// confirm asks the API server for the record of t. A request that wakes an actor needs it, because the local copy can
// lag behind a close.
func (r *taskRecords) confirm(ctx context.Context, t task) error {
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	o, err := r.api.Get(ctx, t.id, metav1.GetOptions{})
	if apierrors.IsNotFound(err) {
		return errNoTask
	}
	if err != nil {
		return err
	}
	if got, err := parseTask(o); err != nil || got != t || !r.now().Before(t.expires) {
		return errNoTask
	}
	return nil
}

func (r *taskRecords) run(ctx context.Context) {
	for ctx.Err() == nil {
		if err := r.sync(ctx); err != nil && ctx.Err() == nil {
			slog.Warn("task records", "err", err)
			time.Sleep(time.Second)
		}
	}
}

// sync lists the records, then follows their changes for the time of relist.
func (r *taskRecords) sync(ctx context.Context) error {
	ctx, cancel := context.WithTimeout(ctx, 2*relist)
	defer cancel()
	start := r.now()
	list, err := r.api.List(ctx, metav1.ListOptions{})
	if err != nil {
		return err
	}
	tasks := map[string]task{}
	for i := range list.Items {
		if t, err := parseTask(&list.Items[i]); err == nil {
			tasks[t.id] = t
		}
	}
	r.mu.Lock()
	r.tasks, r.proven = tasks, start
	r.mu.Unlock()

	seconds := int64(relist / time.Second)
	w, err := r.api.Watch(ctx, metav1.ListOptions{ResourceVersion: list.GetResourceVersion(), TimeoutSeconds: &seconds})
	if err != nil {
		return err
	}
	defer w.Stop()
	for event := range w.ResultChan() {
		o, ok := event.Object.(*unstructured.Unstructured)
		if !ok || event.Type == watch.Error {
			return fmt.Errorf("the watch ended: %v", event.Object)
		}
		t, err := parseTask(o)
		r.mu.Lock()
		if err != nil || event.Type == watch.Deleted {
			delete(r.tasks, o.GetName())
		} else {
			r.tasks[t.id] = t
		}
		r.mu.Unlock()
	}
	return nil
}

func parseTask(o *unstructured.Unstructured) (task, error) {
	field := func(name string) string {
		v, _, _ := unstructured.NestedString(o.Object, "spec", name)
		return v
	}
	expires, err := time.Parse(time.RFC3339, field("expiresAt"))
	t := task{id: o.GetName(), user: field("webUser"), actorUID: field("actorUID"), expires: expires.UTC()}
	if err != nil || !taskID.MatchString(t.id) || !baseCommit.MatchString(field("baseCommit")) ||
		t.user == "" || t.actorUID == "" || o.GetDeletionTimestamp() != nil {
		return task{}, fmt.Errorf("%q is no valid record of an open task", t.id)
	}
	t.actor = t.id + "-" + field("baseCommit")
	return t, nil
}
