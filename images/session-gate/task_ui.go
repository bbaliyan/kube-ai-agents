package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"fmt"
	"io"
	"io/fs"
	"net/http"
	"path"
	"strings"

	"github.com/andybalholm/brotli"
)

// The policy of the page. OpenCode's own lets the page connect to any host and shows HTML of the actor in a frame.
// The sandbox lets the page open no window. The export of a session is a download. The UI asks before it closes over
// unsaved text and can print, which are modals.
const pagePolicy = "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; " +
	"img-src 'self' data: blob:; font-src 'self' data:; media-src 'self' data: blob:; connect-src 'self' data: blob:; " +
	"worker-src 'self' blob:; manifest-src 'self'; frame-src 'none'; object-src 'none'; base-uri 'none'; " +
	"form-action 'none'; frame-ancestors 'none'; sandbox allow-scripts allow-same-origin allow-downloads allow-modals"

var uiTypes = map[string]string{
	".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".wasm": "application/wasm",
	".json": "application/json", ".webmanifest": "application/manifest+json", ".png": "image/png",
	".woff2": "font/woff2", ".otf": "font/otf", ".wav": "audio/wav", ".body": "image/svg+xml; charset=utf-8",
	".txt": "text/plain; charset=utf-8", ".dic": "text/plain; charset=utf-8", ".aff": "text/plain; charset=utf-8",
}

type uiFile struct {
	contentType, etag string
	body              []byte // compressed with brotli
}

type uiFiles map[string]uiFile // by path

func loadUI(dir fs.FS) (uiFiles, error) {
	ui := uiFiles{}
	err := fs.WalkDir(dir, ".", func(name string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		body, err := fs.ReadFile(dir, name)
		if err != nil {
			return err
		}
		contentType := uiTypes[path.Ext(name)]
		if contentType == "" {
			contentType = "application/octet-stream"
		}
		sum := sha256.Sum256(body)
		ui["/"+name] = uiFile{contentType, `"` + base64.RawURLEncoding.EncodeToString(sum[:12]) + `"`, body}
		return nil
	})
	if err != nil {
		return nil, err
	}
	page, ok := ui["/index.html"]
	if !ok {
		return nil, fmt.Errorf("the UI files hold no index.html")
	}
	delete(ui, "/index.html")
	ui["/"] = page
	return ui, nil
}

func (ui uiFiles) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f, ok := ui[rawPath(r)]
	if !ok {
		http.Error(w, "not found", http.StatusNotFound)
		return
	}
	if r.Method != http.MethodGet && r.Method != http.MethodHead {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	h := w.Header()
	h.Set("Content-Type", f.contentType)
	h.Set("Etag", f.etag)
	h.Set("Cache-Control", "no-cache")
	h.Set("Content-Security-Policy", pagePolicy)
	h.Set("X-Content-Type-Options", "nosniff")
	h.Set("Cross-Origin-Opener-Policy", "same-origin")
	h.Set("Cross-Origin-Resource-Policy", "same-origin")
	h.Set("Referrer-Policy", "no-referrer")
	if r.Header.Get("If-None-Match") == f.etag {
		w.WriteHeader(http.StatusNotModified)
		return
	}
	h.Set("Vary", "Accept-Encoding")
	var body io.Reader = bytes.NewReader(f.body)
	if strings.Contains(r.Header.Get("Accept-Encoding"), "br") {
		h.Set("Content-Encoding", "br")
		h.Set("Content-Length", fmt.Sprint(len(f.body)))
	} else {
		body = brotli.NewReader(body) // a browser asks for sounds without compression
	}
	if r.Method == http.MethodGet {
		_, _ = io.Copy(w, body)
	}
}
