# ses-mail-bridge

Receive email for your own domain through **Amazon SES** and deliver it to a mail server at home,
without opening port 25 or exposing your home IP address.

It was built for a self-hosted [SimpleLogin](https://github.com/simple-login/app) alias server
(a ready-made setup is in [`examples/simplelogin`](examples/simplelogin)), but it works in front of
any SMTP server.

```
                 MX
 Sender ──────────────▶ Amazon SES ──▶ S3 (raw message, encrypted, auto-expires)
                            │
                            └──▶ SNS ──▶ SQS ◀── long-poll ── ses-mail-bridge ──SMTP──▶ your server
                                         │                     (outbound HTTPS only)
                                         └──▶ dead-letter queue after 10 failed attempts
```

## Why

- **No inbound ports.** Residential connections often block port 25, and many hosts refuse mail
  from residential IPs anyway. The bridge only makes outbound HTTPS calls to AWS.
- **Nothing is lost while you're offline.** Mail waits in SQS for up to 14 days. A queue message
  is deleted only after your server accepts the mail.
- **SES does the filtering first.** Spam, virus, SPF, DKIM and DMARC verdicts are logged.
  Virus-flagged mail is dropped.
- **Cheap.** For personal volumes, SES receiving, SQS and S3 cost cents a month.

## Contents

| Path | What it is |
|---|---|
| [`bridge/`](bridge) | The bridge (`ghcr.io/sth2258/ses-mail-bridge`) |
| [`postfix/`](postfix) | `ghcr.io/sth2258/sl-postfix`: Postfix for SimpleLogin, configured by environment variables, with an optional outbound relay such as Amazon SES SMTP |
| [`aws/ses-inbound.yaml`](aws/ses-inbound.yaml) | CloudFormation for the receiving pipeline and a least-privilege IAM user |
| [`aws/ses-smtp-send-policy.json`](aws/ses-smtp-send-policy.json) | IAM policy for sending through SES SMTP, restricted to your domain |
| [`examples/simplelogin/`](examples/simplelogin) | A complete SimpleLogin stack using SES in both directions |

## Setup

### 1. Verify your domain in SES

In the SES console for a [region that supports receiving](https://docs.aws.amazon.com/ses/latest/dg/regions.html#region-receive-email),
such as `us-east-1`, create a **domain identity** for `example.com` and publish the DKIM CNAME
records it gives you.

### 2. Create the receiving pipeline

```sh
aws cloudformation deploy --region us-east-1 --stack-name ses-mail-bridge \
  --template-file aws/ses-inbound.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides Domain=example.com
aws cloudformation describe-stacks --region us-east-1 --stack-name ses-mail-bridge \
  --query "Stacks[0].Outputs" --output table
```

Then do the following:

- Activate the rule set once. The command is in the `ActivateRuleSet` output. Only one rule set
  can be active per region: if you already have one, deploy with `CreateRuleSet=false` and
  `RuleSetName=<your active set>`.
- Create an access key for the `BridgeUserName` output: `aws iam create-access-key --user-name <name>`.
- Publish the MX record from the `MxRecord` output, e.g. `example.com. MX 10 inbound-smtp.us-east-1.amazonaws.com.`

### 3. Run the bridge

```sh
docker run -d --name ses-mail-bridge --restart unless-stopped \
  -e SES_QUEUE_URL=https://sqs.us-east-1.amazonaws.com/123456789012/ses-mail-bridge-MailQueue-XXXX \
  -e AWS_REGION=us-east-1 -e AWS_ACCESS_KEY_ID=... -e AWS_SECRET_ACCESS_KEY=... \
  -e MAIL_DOMAINS=example.com -e SMTP_HOST=192.0.2.10 -e SMTP_PORT=25 \
  ghcr.io/sth2258/ses-mail-bridge:0.1.0
```

Send a test message to an address at your domain and watch `docker logs -f ses-mail-bridge`:

```
delivered 0f1e2d... from=someone@example.org to=['me@example.com'] spam=PASS dkim=PASS dmarc=PASS refused=none
```

### Sending mail through SES (optional)

Create an IAM user with [`aws/ses-smtp-send-policy.json`](aws/ses-smtp-send-policy.json)
(replace `example.com` with your domain), then generate **SMTP credentials** for it in the SES console.
Point your server's smarthost at `[email-smtp.<region>.amazonaws.com]:587`. With `sl-postfix`,
set `RELAY_HOST`, `RELAY_USERNAME` and `RELAY_PASSWORD`. New SES accounts start in the sandbox:
request production access to send to arbitrary recipients.

## Configuration

### ses-mail-bridge

| Variable | Default | Description |
|---|---|---|
| `SES_QUEUE_URL` | required | The SQS queue fed by the SES receipt rule (via SNS, raw delivery) |
| `SMTP_HOST` | required | Server to deliver to |
| `SMTP_PORT` | `25` | |
| `MAIL_DOMAINS` | all | Comma-separated recipient domains to deliver. Others are skipped. |
| `SMTP_HELO` | `ses-mail-bridge.<first mail domain>` (or `ses-mail-bridge.localdomain`) | EHLO name. Keep it a fully qualified name: Postfix rejects non-FQDN names from untrusted clients, and the bridge drops mail that gets a permanent rejection |
| `AWS_REGION` | `us-east-1` | |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | | Or any other boto3 credential source (instance role, profile) |
| `DELETE_FROM_S3` | `false` | Delete the raw message from S3 right after delivery instead of waiting for the lifecycle rule |
| `VISIBILITY_TIMEOUT` | `120` | Seconds before a failed delivery is retried |
| `HEALTH_PORT` | `8080` | `GET /healthz`: polling loop alive (for container healthchecks, works without AWS). `GET /readyz`: last SQS poll succeeded |
| `LOG_LEVEL` | `INFO` | |

How failures are handled:
- **Temporary failures** (server down, 4xx): the message stays in the queue and is retried.
- **Permanent failures** (5xx, all recipients refused): the message is dropped and logged.
- **After 10 failed receives**, the message moves to the dead-letter queue.

### sl-postfix

| Variable | Default | Description |
|---|---|---|
| `MAIL_DOMAINS` | required | Comma-separated alias domains |
| `MAIL_HOSTNAME` | first domain | HELO/banner name |
| `SL_EMAIL_HANDLER` | `sl-email:20381` | SimpleLogin's email handler |
| `TRUSTED_NETWORKS` | `127.0.0.0/8 172.16.0.0/12` | Networks allowed to send outbound, on the submission port only |
| `SUBMISSION_PORT` | `10025` | Internal port SimpleLogin sends outbound mail through (`POSTFIX_PORT`). **Never publish it.** |
| `RELAY_HOST` | direct delivery | Smarthost, e.g. `[email-smtp.us-east-1.amazonaws.com]:587` |
| `RELAY_USERNAME` / `RELAY_PASSWORD` / `RELAY_PASSWORD_FILE` | | SMTP AUTH for the smarthost |
| `TLS_CERT_FILE` / `TLS_KEY_FILE` | | Enables STARTTLS for inbound SMTP, if you also accept mail directly |
| `MESSAGE_SIZE_LIMIT` | `26214400` | Bytes |

Port 25 only accepts mail **for** `MAIL_DOMAINS` and never relays, so it is safe to expose or to point
ses-mail-bridge at. Outbound relaying is only possible on `SUBMISSION_PORT` from `TRUSTED_NETWORKS`.
Mount a volume at `/var/spool/postfix` so deferred mail survives container re-creation.

## Limits

- SES receiving accepts messages up to 40 MB, including headers.
- SES email receiving is only available in some regions.
- Bounces that your server generates for unknown recipients go out through your outbound path.
  SES has already accepted the message, so the sender doesn't get an SMTP-time rejection.

## Development

```sh
cd bridge && pip install -r requirements.txt && python -m unittest -v test_bridge
```

Images are built and published for `linux/amd64` and `linux/arm64` by GitHub Actions when a
`v*.*.*` tag is pushed.

## License

MIT. See [LICENSE](LICENSE).

SimpleLogin is a trademark of Proton AG. This project is not affiliated with or endorsed by
Proton, SimpleLogin or Amazon Web Services.
