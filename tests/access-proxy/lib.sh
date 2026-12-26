# shellcheck shell=bash
# What the tests that run the access proxy in Docker share. Source it after setting charts and work.

# shellcheck disable=SC2154 # The test sets charts.
image_of() { sed -n 's/^image: //p' "$charts/$1/values.yaml"; }

# Writes each file of the ConfigMap on stdin to a directory. A file is a block of the YAML or one quoted string.
config_files() {
  mkdir -p "$1"
  python3 -c '
import json, re, sys
out = None
for line in sys.stdin:
    start = re.match(r"  ([a-z_-]+\.[a-z]+): (\||\".*\")$", line)
    if start:
        out = open(f"{sys.argv[1]}/{start[1]}", "w")
        if start[2] != "|":
            out.write(json.loads(start[2]))
            out = None
    elif out and (line.startswith("    ") or not line.strip()):
        out.write(line[4:] or "\n")
    else:
        out = None
' "$1"
}

base64url() { openssl base64 -A | tr '+/' '-_' | tr -d '='; }

# Writes the certificate and the keys of the servers to data/, their CA to keys-ca/, and the key files issuer and other.
make_keys() {
  local modulus key
  mkdir -p "$1/data" "$1/keys-ca"
  openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=servers -addext "subjectAltName=DNS:idp.test,DNS:gitlab.test,DNS:nexus.test" \
    -keyout "$1/data/tls.key" -out "$1/data/tls.pem" 2>/dev/null
  cp "$1/data/tls.pem" "$1/keys-ca/ca.pem"
  for key in issuer other; do openssl genrsa -out "$1/$key.key" 2048 2>/dev/null; done
  modulus="$(openssl rsa -in "$1/issuer.key" -noout -modulus | sed 's/.*=//' | python3 -c 'import sys; sys.stdout.buffer.write(bytes.fromhex(sys.stdin.read()))' | base64url)"
  printf '{"keys":[{"kty":"RSA","kid":"k1","use":"sig","alg":"RS256","n":"%s","e":"AQAB"}]}' "$modulus" >"$1/data/jwks.json"
}

# key, subject, audience, seconds until the expiry
# shellcheck disable=SC2154 # The test sets work.
sign_token() {
  local signed
  signed="$(printf '{"alg":"RS256","typ":"JWT","kid":"k1"}' | base64url).$(printf '{"iss":"https://idp.test","sub":"%s","aud":["%s"],"exp":%d}' "$2" "$3" "$(($(date +%s) + $4))" | base64url)"
  printf '%s.%s' "$signed" "$(printf '%s' "$signed" | openssl dgst -sha256 -sign "$work/$1.key" | base64url)"
}
