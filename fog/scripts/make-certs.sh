#!/usr/bin/env bash
# Creates a private certificate authority (CA) for this hospital and a certificate for the fog node.
# Usage: scripts/make-certs.sh <fog-node-ip>      Example: scripts/make-certs.sh 192.168.1.50
set -euo pipefail
IP="${1:?Give the LAN IP address of the fog node}"
cd "$(dirname "$0")/.."
mkdir -p certs && cd certs
if [ ! -f ca.key ]; then
  openssl req -x509 -newkey rsa:3072 -nodes -days 3650 -keyout ca.key -out ca.crt \
    -subj "/CN=Hospital Fog CA" -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
fi
openssl req -newkey rsa:2048 -nodes -keyout fog.key -out fog.csr -subj "/CN=fog.local" 2>/dev/null
printf 'subjectAltName=DNS:fog.local,DNS:localhost,IP:%s,IP:127.0.0.1\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\nauthorityKeyIdentifier=keyid\n' "$IP" > ext.cnf
openssl x509 -req -in fog.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 825 -extfile ext.cnf -out fog.crt 2>/dev/null
rm fog.csr ext.cnf
chmod 600 ca.key
chmod 644 fog.key   # read by the container's own user; keep this folder private to you
echo "Done. Copy certs/ca.crt (only this file) to every laptop."
openssl x509 -in fog.crt -noout -ext subjectAltName -enddate
