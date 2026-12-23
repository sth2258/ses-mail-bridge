#!/bin/sh
# Create the DKIM and OpenID keys SimpleLogin needs (idempotent). Requires openssl.
set -eu
mkdir -p sl/keys sl/pgp sl/upload
cd sl/keys
[ -f dkim.key ]   || { openssl genrsa -out dkim.key 2048 2>/dev/null; openssl rsa -in dkim.key -pubout -out dkim.pub.key 2>/dev/null; }
[ -f openid.key ] || { openssl genrsa -out openid.key 2048 2>/dev/null; openssl rsa -in openid.key -pubout -out openid.pub.key 2>/dev/null; }
echo "DKIM TXT record for dkim._domainkey:"
printf 'v=DKIM1; k=rsa; p=%s\n' "$(grep -v '^-' dkim.pub.key | tr -d '\n')"
