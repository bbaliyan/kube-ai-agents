package main

import (
	"crypto/sha256"
	"encoding/hex"
	"regexp"
	"strings"

	metav1 "k8s.io/apimachinery/pkg/apis/meta/v1"
	"k8s.io/apimachinery/pkg/runtime"
	"k8s.io/apimachinery/pkg/runtime/schema"
)

var groupVersion = schema.GroupVersion{Group: "opencode.bbaliyan.github.io", Version: "v1alpha1"}

const actorFinalizer = "opencode.bbaliyan.github.io/actor"

// Phases of a session.
const (
	phaseQueued    = "Queued"    // waits for a free worker
	phaseStarting  = "Starting"  // the actor runs, OpenCode does not answer yet
	phaseRunning   = "Running"   // OpenCode answers; the proxy forwards
	phaseSuspended = "Suspended" // the actor sleeps; the proxy shows the sleeping page
	phaseFailed    = "Failed"
)

// Session is one OpenCode session, served by one actor of the template.
type Session struct {
	metav1.TypeMeta   `json:",inline"`
	metav1.ObjectMeta `json:"metadata,omitempty"`
	Spec              SessionSpec   `json:"spec"`
	Status            SessionStatus `json:"status,omitempty"`
}

type SessionSpec struct {
	Owner      string   `json:"owner"`
	Profile    string   `json:"profile"`
	Connectors []string `json:"connectors,omitempty"`
	Grants     []Grant  `json:"grants,omitempty"`
}

// Grant is a host that the owner approved for this session.
type Grant struct {
	Host string `json:"host"`
	Port int32  `json:"port"`
}

type SessionStatus struct {
	Phase   string `json:"phase,omitempty"`
	Message string `json:"message,omitempty"`
	// QueuedAt orders the sessions that wait for a worker.
	QueuedAt *metav1.Time `json:"queuedAt,omitempty"`
	// LastBusy is the last time OpenCode ran a turn that did not wait for the user.
	LastBusy *metav1.Time `json:"lastBusy,omitempty"`
	// OpenCodeSession is the OpenCode session that the controller created with the agent of the profile.
	OpenCodeSession string `json:"opencodeSession,omitempty"`
	// Egress is the hash of the egress policy that the actor has.
	Egress string `json:"egress,omitempty"`
	// Inbox holds what the owner sent while the actor slept. It is posted after the wake.
	Inbox []InboxItem `json:"inbox,omitempty"`
}

// InboxItem is a message (Text) or the reply to a permission prompt (PermissionID and Decision).
// An empty item only wakes the session.
type InboxItem struct {
	// ID is the OpenCode message ID, so a retried prompt is not sent twice.
	ID           string `json:"id"`
	SessionID    string `json:"sessionID,omitempty"`
	Text         string `json:"text,omitempty"`
	PermissionID string `json:"permissionID,omitempty"`
	Decision     string `json:"decision,omitempty"`
}

type SessionList struct {
	metav1.TypeMeta `json:",inline"`
	metav1.ListMeta `json:"metadata,omitempty"`
	Items           []Session `json:"items"`
}

func (s *Session) DeepCopyObject() runtime.Object { return s.DeepCopy() }

func (s *Session) DeepCopy() *Session {
	out := *s
	s.ObjectMeta.DeepCopyInto(&out.ObjectMeta)
	out.Spec.Connectors = append([]string(nil), s.Spec.Connectors...)
	out.Spec.Grants = append([]Grant(nil), s.Spec.Grants...)
	out.Status.QueuedAt = s.Status.QueuedAt.DeepCopy()
	out.Status.LastBusy = s.Status.LastBusy.DeepCopy()
	out.Status.Inbox = append([]InboxItem(nil), s.Status.Inbox...)
	return &out
}

func (l *SessionList) DeepCopyObject() runtime.Object {
	out := *l
	l.ListMeta.DeepCopyInto(&out.ListMeta)
	out.Items = make([]Session, len(l.Items))
	for i := range l.Items {
		out.Items[i] = *l.Items[i].DeepCopy()
	}
	return &out
}

func addToScheme(s *runtime.Scheme) error {
	s.AddKnownTypes(groupVersion, &Session{}, &SessionList{})
	metav1.AddToGroupVersion(s, groupVersion)
	return nil
}

var notKeyChars = regexp.MustCompile(`[^a-z0-9]+`)

// userKey names a user in a credential URI and in Secret names. It is readable, and the hash keeps two
// owners apart when they differ only in characters that the readable part drops.
func userKey(owner string) string {
	sum := sha256.Sum256([]byte(owner))
	readable := strings.Trim(notKeyChars.ReplaceAllString(strings.ToLower(owner), "-"), "-")
	if len(readable) > 40 {
		readable = strings.TrimRight(readable[:40], "-")
	}
	if readable == "" {
		return hex.EncodeToString(sum[:6])
	}
	return readable + "-" + hex.EncodeToString(sum[:4])
}
