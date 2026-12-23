"""ses-mail-bridge: deliver mail received by Amazon SES to a local SMTP server.

Amazon SES accepts mail for your domain (MX -> inbound-smtp.<region>.amazonaws.com), stores
each message in S3 and publishes a notification to SNS, which feeds an SQS queue. This
service long-polls that queue, downloads the raw message from S3 and injects it into a local
SMTP server (for example the Postfix in front of SimpleLogin) with the original envelope.

Delivery guarantees:
  * A queue message is deleted only after the SMTP server accepted the mail, so nothing is lost
    while the local server is down: SQS retries until its retention ends, then the dead-letter queue.
  * Permanent (5xx) SMTP rejections are dropped instead of retried forever.
  * Mail flagged as a virus by SES is dropped.
"""
import json
import logging
import os
import signal
import smtplib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import boto3

__version__ = "0.1.1"

log = logging.getLogger("ses-mail-bridge")


class Config:
    def __init__(self, env=os.environ):
        self.queue_url = env["SES_QUEUE_URL"]
        self.region = env.get("AWS_REGION", "us-east-1")
        domains = env.get("MAIL_DOMAINS", "")
        self.domains = {d.strip().lower().lstrip("@") for d in domains.split(",") if d.strip()}
        self.smtp_host = env["SMTP_HOST"]
        self.smtp_port = int(env.get("SMTP_PORT", "25"))
        # Postfix-style servers reject a HELO that is not a fully qualified name (reject_non_fqdn_helo_hostname)
        # unless the client is trusted, and the bridge drops mail on a permanent rejection, so the default must be
        # an FQDN. Use a name under the first mail domain; it only has to be well-formed, not resolvable.
        first = min(self.domains) if self.domains else "localdomain"
        self.smtp_helo = env.get("SMTP_HELO") or f"ses-mail-bridge.{first}"
        self.delete_from_s3 = env.get("DELETE_FROM_S3", "false").lower() in ("1", "true", "yes")
        self.health_port = int(env.get("HEALTH_PORT", "8080"))
        self.visibility_timeout = int(env.get("VISIBILITY_TIMEOUT", "120"))
        self.log_level = env.get("LOG_LEVEL", "INFO").upper()


class Bridge:
    def __init__(self, cfg, sqs=None, s3=None, smtp_factory=smtplib.SMTP):
        self.cfg = cfg
        self.sqs = sqs or boto3.client("sqs", region_name=cfg.region)
        self.s3 = s3 or boto3.client("s3", region_name=cfg.region)
        self.smtp_factory = smtp_factory
        self.last_poll_ok = 0.0
        self.last_attempt = time.time()
        self.stopping = threading.Event()

    def wanted(self, recipient):
        return not self.cfg.domains or recipient.lower().rsplit("@", 1)[-1] in self.cfg.domains

    def handle(self, body):
        """Process one queue message body. Returns True when the queue message can be deleted."""
        note = json.loads(body)
        if "Message" in note and "Type" in note:  # SNS envelope (raw message delivery disabled)
            note = json.loads(note["Message"])
        if note.get("notificationType") != "Received":
            log.info("ignoring notification type %s", note.get("notificationType"))
            return True
        receipt, mail = note["receipt"], note["mail"]
        msg_id = mail.get("messageId")
        if receipt.get("virusVerdict", {}).get("status") == "FAIL":
            log.warning("dropping virus-flagged message %s from %s", msg_id, mail.get("source"))
            return True
        recipients = [r for r in receipt.get("recipients", []) if self.wanted(r)]
        if not recipients:
            log.info("no recipients for configured domains in %s, skipping", msg_id)
            return True
        action = receipt["action"]
        if action.get("type") != "S3":
            log.error("message %s has receipt action %s; the receipt rule must use an S3 action", msg_id, action.get("type"))
            return True
        bucket, key = action["bucketName"], action["objectKey"]
        raw = self.s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        sender = mail.get("source") or ""
        with self.smtp_factory(self.cfg.smtp_host, self.cfg.smtp_port, timeout=60) as smtp:
            smtp.ehlo(self.cfg.smtp_helo)
            refused = smtp.sendmail(sender, recipients, raw)
        log.info("delivered %s from=%s to=%s spam=%s dkim=%s dmarc=%s refused=%s", msg_id, sender, recipients,
                 receipt.get("spamVerdict", {}).get("status"), receipt.get("dkimVerdict", {}).get("status"),
                 receipt.get("dmarcVerdict", {}).get("status"), refused or "none")
        if self.cfg.delete_from_s3:
            try:
                self.s3.delete_object(Bucket=bucket, Key=key)
            except Exception as e:  # deletion is best effort; the bucket lifecycle rule is the backstop
                log.warning("could not delete s3://%s/%s: %s", bucket, key, e)
        return True

    def poll_once(self):
        self.last_attempt = time.time()
        resp = self.sqs.receive_message(QueueUrl=self.cfg.queue_url, MaxNumberOfMessages=10,
                                        WaitTimeSeconds=20, VisibilityTimeout=self.cfg.visibility_timeout)
        self.last_poll_ok = time.time()
        for m in resp.get("Messages", []):
            try:
                if self.handle(m["Body"]):
                    self.sqs.delete_message(QueueUrl=self.cfg.queue_url, ReceiptHandle=m["ReceiptHandle"])
            except smtplib.SMTPResponseException as e:
                if 500 <= e.smtp_code < 600:
                    log.error("permanent SMTP rejection %s %s; dropping", e.smtp_code, e.smtp_error)
                    self.sqs.delete_message(QueueUrl=self.cfg.queue_url, ReceiptHandle=m["ReceiptHandle"])
                else:
                    log.error("temporary SMTP failure %s; will retry", e)
            except smtplib.SMTPRecipientsRefused as e:
                log.error("all recipients refused %s; dropping", e.recipients)
                self.sqs.delete_message(QueueUrl=self.cfg.queue_url, ReceiptHandle=m["ReceiptHandle"])
            except Exception as e:
                log.exception("delivery failed, will retry after the visibility timeout: %s", e)

    def run(self):
        log.info("ses-mail-bridge %s polling %s -> %s:%s (domains: %s)", __version__, self.cfg.queue_url,
                 self.cfg.smtp_host, self.cfg.smtp_port, ", ".join(sorted(self.cfg.domains)) or "all")
        while not self.stopping.is_set():
            try:
                self.poll_once()
            except Exception as e:
                log.error("SQS receive failed: %s", e)
                self.last_attempt = time.time()
                self.stopping.wait(15)


def serve_health(bridge, port):
    """/healthz: the polling loop is alive (works without AWS access, used by container healthchecks).
    /readyz: the last SQS poll succeeded within 90 seconds (AWS credentials and queue are working)."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            now = time.time()
            checks = {"/healthz": now - bridge.last_attempt < 90, "/readyz": now - bridge.last_poll_ok < 90}
            if self.path not in checks:
                code = 404
            else:
                code = 200 if checks[self.path] else 503
            self.send_response(code)
            self.end_headers()
            self.wfile.write(b"ok\n" if code == 200 else b"unavailable\n")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    cfg = Config()
    logging.basicConfig(level=cfg.log_level, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("botocore").setLevel(logging.WARNING)
    bridge = Bridge(cfg)
    signal.signal(signal.SIGTERM, lambda *_: bridge.stopping.set())
    serve_health(bridge, cfg.health_port)
    bridge.run()


if __name__ == "__main__":
    main()
