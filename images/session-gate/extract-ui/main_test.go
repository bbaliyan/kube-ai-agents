package main

import (
	"encoding/binary"
	"os"
	"path/filepath"
	"testing"
)

func archive(index, bodies string) []byte {
	b := append([]byte(`noise {"index.html": 1} `), binary.LittleEndian.AppendUint32(nil, uint32(len(index)))...)
	return append(append(b, index...), bodies...)
}

func TestFilesAreTakenOut(t *testing.T) {
	dir := t.TempDir()
	n, err := extract(archive(`{"index.html":[0,3],"app.js":[3,2],"assets/a.png":[5,1]}`, "abcdef"), dir)
	if err != nil || n != 3 {
		t.Fatalf("got %d files and %v", n, err)
	}
	for name, want := range map[string]string{"index.html": "abc", "app.js": "de", "assets/a.png": "f"} {
		if got, _ := os.ReadFile(filepath.Join(dir, name)); string(got) != want {
			t.Errorf("%s holds %q, want %q", name, got, want)
		}
	}
}

func TestTheBuildFailsWhenTheBinaryHoldsNoUsableArchive(t *testing.T) {
	for name, b := range map[string][]byte{
		"empty":              nil,
		"no archive":         []byte(`some binary {"a": 1} with JSON`),
		"no page":            archive(`{"app.js":[0,1]}`, "a"),
		"no app":             archive(`{"index.html":[0,1]}`, "a"),
		"cut":                archive(`{"index.html":[0,1],"app.js":[1,9]}`, "ab"),
		"empty file":         archive(`{"index.html":[0,1],"app.js":[1,0]}`, "ab"),
		"negative offset":    archive(`{"index.html":[0,1],"app.js":[-1,1]}`, "ab"),
		"path out of the UI": archive(`{"index.html":[0,1],"app.js":[1,1],"../x":[0,1]}`, "ab"),
	} {
		if n, err := extract(b, t.TempDir()); err == nil {
			t.Errorf("%s: took out %d files", name, n)
		}
	}
}
