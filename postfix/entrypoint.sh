#!/bin/sh
# Configure Postfix for SimpleLogin from environment variables, then run it in the foreground.
#
# Required:
#   MAIL_DOMAINS        comma-separated alias domains handled by SimpleLogin (example.com,example.net)
# Optional:
#   MAIL_HOSTNAME       FQDN used in HELO/banner (default: first domain)
#   SL_EMAIL_HANDLER    host:port of SimpleLogin's email handler (default: sl-email:20381)
#   TRUSTED_NETWORKS    networks allowed to relay outbound (default: 127.0.0.0/8 172.16.0.0/12)
#   RELAY_HOST          outbound smarthost, e.g. [email-smtp.us-east-1.amazonaws.com]:587 (default: direct delivery)
#   RELAY_USERNAME / RELAY_PASSWORD (or RELAY_PASSWORD_FILE)  SMTP AUTH for RELAY_HOST
#   TLS_CERT_FILE / TLS_KEY_FILE   enable STARTTLS for inbound SMTP
#   MESSAGE_SIZE_LIMIT  bytes (default 26214400)
set -eu

: "${MAIL_DOMAINS:?MAIL_DOMAINS is required}"
DOMAINS=$(echo "$MAIL_DOMAINS" | tr ',' ' ' | xargs)
FIRST=${DOMAINS%% *}
HOSTNAME_=${MAIL_HOSTNAME:-$FIRST}
HANDLER=${SL_EMAIL_HANDLER:-sl-email:20381}
H_HOST=${HANDLER%:*}
H_PORT=${HANDLER##*:}
TRANSPORTS=""
for d in $DOMAINS; do TRANSPORTS="$TRANSPORTS $d=smtp:[$H_HOST]:$H_PORT"; done

pc() { postconf -e "$1"; }
pc "compatibility_level = 3.6"
pc "myhostname = $HOSTNAME_"
pc "mydomain = $FIRST"
pc "myorigin = $FIRST"
pc "mydestination ="
pc "local_recipient_maps ="
pc "local_transport = error:local delivery is disabled"
pc "alias_maps ="
pc "alias_database ="
pc "inet_interfaces = all"
pc "inet_protocols = ipv4"
pc "maillog_file = /dev/stdout"
pc "smtputf8_enable = no"
pc "mynetworks = ${TRUSTED_NETWORKS:-127.0.0.0/8 172.16.0.0/12}"
pc "relay_domains = $(echo "$DOMAINS" | tr ' ' ',')"
pc "transport_maps = inline:{${TRANSPORTS# }}"
pc "smtp_tls_policy_maps = inline:{ [$H_HOST]:$H_PORT=none }"
pc "message_size_limit = ${MESSAGE_SIZE_LIMIT:-26214400}"
pc "smtp_tls_CAfile = /etc/ssl/certs/ca-certificates.crt"

if [ -n "${RELAY_HOST:-}" ]; then
  pc "relayhost = $RELAY_HOST"
  pc "smtp_tls_security_level = encrypt"
  PASS=${RELAY_PASSWORD:-}
  [ -n "${RELAY_PASSWORD_FILE:-}" ] && PASS=$(cat "$RELAY_PASSWORD_FILE")
  if [ -n "${RELAY_USERNAME:-}" ]; then
    umask 077
    printf '%s %s:%s\n' "$RELAY_HOST" "$RELAY_USERNAME" "$PASS" > /etc/postfix/sasl_passwd
    chown root:postfix /etc/postfix/sasl_passwd; chmod 640 /etc/postfix/sasl_passwd
    pc "smtp_sasl_auth_enable = yes"
    pc "smtp_sasl_password_maps = texthash:/etc/postfix/sasl_passwd"
    pc "smtp_sasl_security_options = noanonymous"
    pc "smtp_sasl_tls_security_options = noanonymous"
  fi
else
  pc "relayhost ="
  pc "smtp_tls_security_level = may"
fi

if [ -n "${TLS_CERT_FILE:-}" ] && [ -n "${TLS_KEY_FILE:-}" ]; then
  pc "smtpd_tls_cert_file = $TLS_CERT_FILE"
  pc "smtpd_tls_key_file = $TLS_KEY_FILE"
  pc "smtpd_tls_security_level = may"
fi

# Anti-abuse: only trusted networks may relay; everyone else may only deliver to our domains.
pc "disable_vrfy_command = yes"
pc "smtpd_helo_required = yes"
pc "smtpd_delay_reject = yes"
pc "smtpd_helo_restrictions = permit_mynetworks, reject_invalid_helo_hostname, reject_non_fqdn_helo_hostname"
pc "smtpd_sender_restrictions = permit_mynetworks, reject_non_fqdn_sender, reject_unknown_sender_domain"
pc "smtpd_recipient_restrictions = permit_mynetworks, reject_unauth_destination, reject_non_fqdn_recipient"
pc "smtpd_relay_restrictions = permit_mynetworks, reject_unauth_destination"
pc "smtpd_client_connection_rate_limit = 30"
pc "anvil_rate_time_unit = 60s"

newaliases 2>/dev/null || true
echo "sl-postfix: domains=[$DOMAINS] handler=$HANDLER relay=${RELAY_HOST:-direct}"
exec postfix start-fg
