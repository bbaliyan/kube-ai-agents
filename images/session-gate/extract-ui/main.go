// Command extract-ui takes the files of the web UI out of the OpenCode binary.
// Usage: extract-ui <opencode binary> <directory>
//
// OpenCode publishes no archive of its UI. The binary holds one: the length of an index (uint32, little endian),
// the index as JSON ({name: [offset, size]}), then the files, each compressed with brotli. The format is internal
// to OpenCode, so an update can break it. The command then fails, and so does the build of the image.
//
// The page also gets a script of the gate, before the scripts of OpenCode. See gate-links.js.
package main

import (
	"bytes"
	_ "embed"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"

	"github.com/andybalholm/brotli"
)

const maxIndex = 1 << 20

//go:embed gate-links.js
var gateLinks []byte

// The script goes right after the charset of the page, which is before the first script of OpenCode.
const (
	charset = `<meta charset="utf-8">`
	linkTag = `<script src="/gate-links.js"></script>`
)

func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: extract-ui <opencode binary> <directory>")
		os.Exit(2)
	}
	binary, err := os.ReadFile(os.Args[1])
	if err == nil {
		var n int
		if n, err = extract(binary, os.Args[2]); err == nil {
			err = addScript(os.Args[2])
		}
		if err == nil {
			fmt.Printf("extract-ui: %d files\n", n)
			return
		}
	}
	fmt.Fprintln(os.Stderr, "extract-ui:", err)
	os.Exit(1)
}

// extract writes each file as it is in the archive, so still compressed.
func extract(b []byte, dir string) (int, error) {
	index, bodies := find(b)
	if index == nil {
		return 0, fmt.Errorf("the binary holds no UI archive")
	}
	for name, at := range index {
		if !filepath.IsLocal(name) {
			return 0, fmt.Errorf("the archive holds the path %q", name)
		}
		offset, size := at[0], at[1]
		if offset < 0 || size <= 0 || offset > len(bodies) || size > len(bodies)-offset {
			return 0, fmt.Errorf("%s is empty or outside the archive", name)
		}
		file := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Dir(file), 0o755); err != nil {
			return 0, err
		}
		if err := os.WriteFile(file, bodies[offset:offset+size], 0o644); err != nil {
			return 0, err
		}
	}
	return len(index), nil
}

// addScript writes the script of the gate next to the files and loads it in the page.
func addScript(dir string) error {
	file := filepath.Join(dir, "index.html")
	compressed, err := os.ReadFile(file)
	if err != nil {
		return err
	}
	page, err := io.ReadAll(brotli.NewReader(bytes.NewReader(compressed)))
	if err != nil {
		return fmt.Errorf("index.html: %w", err)
	}
	head, rest, ok := bytes.Cut(page, []byte(charset))
	if !ok || bytes.Contains(head, []byte("<script")) {
		return fmt.Errorf("index.html has no place for the script of the gate")
	}
	script, err := os.OpenFile(filepath.Join(dir, "gate-links.js"), os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		return err
	}
	_, err = script.Write(compress(gateLinks))
	if err = errors.Join(err, script.Close()); err != nil {
		return err
	}
	return os.WriteFile(file, compress(bytes.Join([][]byte{head, []byte(charset + linkTag), rest}, nil)), 0o644)
}

func compress(b []byte) []byte {
	var out bytes.Buffer
	w := brotli.NewWriterLevel(&out, brotli.BestCompression)
	_, _ = w.Write(b)
	_ = w.Close()
	return out.Bytes()
}

func find(b []byte) (index map[string][2]int, bodies []byte) {
	open := []byte(`{"`)
	for from := 4; from < len(b); {
		i := bytes.Index(b[from:], open)
		if i < 0 {
			return nil, nil
		}
		i += from
		from = i + 1
		size := int(binary.LittleEndian.Uint32(b[i-4:]))
		if size > maxIndex || size > len(b)-i || size < len(open) || b[i+size-1] != '}' {
			continue
		}
		index = nil
		if json.Unmarshal(b[i:i+size], &index) != nil {
			continue
		}
		if _, ok := index["index.html"]; !ok {
			continue
		}
		if _, ok := index["app.js"]; ok {
			return index, b[i+size:]
		}
	}
	return nil, nil
}
