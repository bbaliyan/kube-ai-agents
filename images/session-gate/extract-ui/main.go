// Command extract-ui takes the files of the web UI out of the OpenCode binary.
// Usage: extract-ui <opencode binary> <directory>
//
// OpenCode publishes no archive of its UI. The binary holds one: the length of an index (uint32, little endian),
// the index as JSON ({name: [offset, size]}), then the files, each compressed with brotli. The format is internal
// to OpenCode, so an update can break it. The command then fails, and so does the build of the image.
package main

import (
	"bytes"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

const maxIndex = 1 << 20

func main() {
	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr, "usage: extract-ui <opencode binary> <directory>")
		os.Exit(2)
	}
	binary, err := os.ReadFile(os.Args[1])
	if err == nil {
		var n int
		if n, err = extract(binary, os.Args[2]); err == nil {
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
