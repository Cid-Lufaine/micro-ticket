#!/usr/bin/env bash
# Generates a local Root CA + SAN TLS certificate for https://localhost (Traefik edge).
# Certificates are written to deploy/platform/certs/ (gitignored; private keys are never committed).
set -euo pipefail
export MSYS_NO_PATHCONV=1 # Git Bash: "/CN=..." is not a path

cd "$(dirname "$0")/.."
CERT_DIR="deploy/platform/certs"
mkdir -p "$CERT_DIR"

if [ ! -f "$CERT_DIR/ca.key" ] || [ ! -f "$CERT_DIR/ca.crt" ]; then
  echo "Generating TicketGuard Local Dev Root CA..."
  openssl genrsa -out "$CERT_DIR/ca.key" 2048 2>/dev/null
  openssl req -x509 -new -nodes -key "$CERT_DIR/ca.key" -sha256 -days 3650 \
    -subj "/CN=TicketGuard Local Dev CA/O=TicketGuard" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out "$CERT_DIR/ca.crt"
fi

echo "Generating localhost SAN certificate (valid 825 days)..."
openssl genrsa -out "$CERT_DIR/localhost.key" 2048 2>/dev/null
openssl req -new -key "$CERT_DIR/localhost.key" \
  -subj "/CN=localhost/O=TicketGuard" \
  -out "$CERT_DIR/localhost.csr"

cat > "$CERT_DIR/localhost.ext" <<'EOF'
authorityKeyIdentifier=keyid,issuer
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=DNS:localhost,DNS:traefik,IP:127.0.0.1,IP:::1
EOF

openssl x509 -req -in "$CERT_DIR/localhost.csr" \
  -CA "$CERT_DIR/ca.crt" -CAkey "$CERT_DIR/ca.key" -CAcreateserial \
  -out "$CERT_DIR/localhost.crt" -days 825 -sha256 \
  -extfile "$CERT_DIR/localhost.ext" 2>/dev/null

rm -f "$CERT_DIR/localhost.csr" "$CERT_DIR/localhost.ext"
chmod 600 "$CERT_DIR/ca.key" "$CERT_DIR/localhost.key"

cat > "$CERT_DIR/tls.yaml" <<'EOF'
tls:
  stores:
    default:
      defaultCertificate:
        certFile: /etc/traefik/certs/localhost.crt
        keyFile: /etc/traefik/certs/localhost.key
  certificates:
    - certFile: /etc/traefik/certs/localhost.crt
      keyFile: /etc/traefik/certs/localhost.key
EOF

echo "OK  Local TLS certificate written to $CERT_DIR/localhost.crt"
echo "    Load it:  docker restart ticketguard-platform-traefik-1"
echo "    To remove the browser 'Not Secure' warning, trust the Root CA once:"
case "$(uname -s)" in
  MINGW* | MSYS* | CYGWIN*) echo "    certutil -user -addstore Root \"$(cygpath -w "$PWD/$CERT_DIR/ca.crt")\"" ;;
  *) echo "    (macOS) sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain \"$PWD/$CERT_DIR/ca.crt\"" ;;
esac
