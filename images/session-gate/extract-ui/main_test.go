package main

import (
	"bytes"
	"encoding/binary"
	"io"
	"os"
	"path/filepath"
	"testing"

	"github.com/andybalholm/brotli"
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

// ui writes a directory with the given page, compressed as in the archive.
func ui(t *testing.T, page []byte) string {
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "index.html"), page, 0o644); err != nil {
		t.Fatal(err)
	}
	return dir
}

func plain(t *testing.T, dir, name string) string {
	b, err := os.ReadFile(filepath.Join(dir, name))
	if err == nil {
		b, err = io.ReadAll(brotli.NewReader(bytes.NewReader(b)))
	}
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func TestThePageLoadsTheScriptOfTheGateFirst(t *testing.T) {
	dir := ui(t, compress([]byte(`<meta charset="utf-8"><script type="module" src="boot.js"></script>`)))
	if err := addScript(dir); err != nil {
		t.Fatal(err)
	}
	want := `<meta charset="utf-8"><script src="/gate-links.js"></script><script type="module" src="boot.js"></script>`
	if got := plain(t, dir, "index.html"); got != want {
		t.Errorf("the page is %q", got)
	}
	if got := plain(t, dir, "gate-links.js"); got != string(gateLinks) {
		t.Errorf("the script is %q", got)
	}
}

func TestTheBuildFailsWhenThePageHasNoPlaceForTheScript(t *testing.T) {
	for name, page := range map[string][]byte{
		"not compressed":   []byte(`<meta charset="utf-8">`),
		"no place":         compress([]byte(`<title>x</title>`)),
		"a script earlier": compress([]byte(`<script src="boot.js"></script><meta charset="utf-8">`)),
	} {
		if addScript(ui(t, page)) == nil {
			t.Errorf("%s: no error", name)
		}
	}
	if addScript(t.TempDir()) == nil {
		t.Error("no page: no error")
	}
	dir := ui(t, compress([]byte(`<meta charset="utf-8">`)))
	if err := os.WriteFile(filepath.Join(dir, "gate-links.js"), nil, 0o644); err != nil {
		t.Fatal(err)
	}
	if addScript(dir) == nil {
		t.Error("the archive holds the name of the script: no error")
	}
}
