# Changelog

## 0.1.1
- ses-mail-bridge: the default EHLO name is now a fully qualified name (`ses-mail-bridge.<first mail domain>`,
  or `ses-mail-bridge.localdomain` without `MAIL_DOMAINS`) instead of `ses-mail-bridge`. Postfix rejects a
  non-FQDN HELO from untrusted clients (for example sl-postfix's published port), and a permanent rejection
  made the bridge drop the message. `SMTP_HELO` still overrides it.

## 0.1.0
- First release: `ses-mail-bridge` (SQS/S3 to SMTP delivery with health endpoint) and `sl-postfix`
  (Postfix for SimpleLogin configured from environment variables, optional SMTP relay such as Amazon SES).
- CloudFormation template for the SES inbound pipeline and least-privilege IAM.
- SimpleLogin docker compose example.
