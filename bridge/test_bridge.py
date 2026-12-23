import io
import json
import smtplib
import unittest
from unittest import mock

from bridge import Bridge, Config


def notification(recipients, virus="PASS", action_type="S3", wrap_sns=False):
    note = {
        "notificationType": "Received",
        "mail": {"messageId": "m1", "source": "sender@example.org"},
        "receipt": {
            "recipients": recipients,
            "virusVerdict": {"status": virus},
            "spamVerdict": {"status": "PASS"},
            "dkimVerdict": {"status": "PASS"},
            "dmarcVerdict": {"status": "PASS"},
            "action": {"type": action_type, "bucketName": "bucket", "objectKey": "inbound/m1"},
        },
    }
    if wrap_sns:
        return json.dumps({"Type": "Notification", "Message": json.dumps(note)})
    return json.dumps(note)


class FakeSMTP:
    instances = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.sent = host, port, []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self, name):
        self.helo = name

    def sendmail(self, sender, rcpts, raw):
        self.sent.append((sender, rcpts, raw))
        return {}


def make(domains="example.com", delete="false"):
    cfg = Config({"SES_QUEUE_URL": "https://sqs.example/q", "SMTP_HOST": "postfix", "SMTP_PORT": "2525",
                  "MAIL_DOMAINS": domains, "DELETE_FROM_S3": delete})
    s3 = mock.Mock()
    s3.get_object.return_value = {"Body": io.BytesIO(b"raw message")}
    sqs = mock.Mock()
    FakeSMTP.instances = []
    return Bridge(cfg, sqs=sqs, s3=s3, smtp_factory=FakeSMTP), sqs, s3


class BridgeTests(unittest.TestCase):
    def test_default_helo_is_fqdn_under_first_domain(self):
        b, _, _ = make(domains="zeta.org, example.com")
        b.handle(notification(["a@example.com"]))
        self.assertEqual(FakeSMTP.instances[0].helo, "ses-mail-bridge.example.com")

    def test_default_helo_without_domains_and_override(self):
        base = {"SES_QUEUE_URL": "q", "SMTP_HOST": "h"}
        self.assertEqual(Config(base).smtp_helo, "ses-mail-bridge.localdomain")
        self.assertEqual(Config({**base, "SMTP_HELO": "mx.example.net"}).smtp_helo, "mx.example.net")

    def test_delivers_with_envelope_and_filters_domains(self):
        b, _, s3 = make()
        self.assertTrue(b.handle(notification(["a@example.com", "b@other.net"])))
        smtp = FakeSMTP.instances[0]
        self.assertEqual((smtp.host, smtp.port), ("postfix", 2525))
        self.assertEqual(smtp.sent, [("sender@example.org", ["a@example.com"], b"raw message")])
        s3.delete_object.assert_not_called()

    def test_empty_domain_list_delivers_everything(self):
        b, _, _ = make(domains="")
        b.handle(notification(["a@example.com", "b@other.net"]))
        self.assertEqual(FakeSMTP.instances[0].sent[0][1], ["a@example.com", "b@other.net"])

    def test_sns_envelope_is_unwrapped(self):
        b, _, _ = make()
        self.assertTrue(b.handle(notification(["a@example.com"], wrap_sns=True)))
        self.assertEqual(len(FakeSMTP.instances), 1)

    def test_virus_is_dropped_without_delivery(self):
        b, _, s3 = make()
        self.assertTrue(b.handle(notification(["a@example.com"], virus="FAIL")))
        self.assertEqual(FakeSMTP.instances, [])
        s3.get_object.assert_not_called()

    def test_non_s3_action_is_skipped(self):
        b, _, _ = make()
        self.assertTrue(b.handle(notification(["a@example.com"], action_type="SNS")))
        self.assertEqual(FakeSMTP.instances, [])

    def test_optional_s3_delete(self):
        b, _, s3 = make(delete="true")
        b.handle(notification(["a@example.com"]))
        s3.delete_object.assert_called_once_with(Bucket="bucket", Key="inbound/m1")

    def test_queue_message_kept_on_temporary_failure_and_dropped_on_permanent(self):
        b, sqs, _ = make()
        sqs.receive_message.return_value = {"Messages": [{"Body": notification(["a@example.com"]), "ReceiptHandle": "h"}]}
        with mock.patch.object(b, "handle", side_effect=smtplib.SMTPResponseException(451, b"try later")):
            b.poll_once()
        sqs.delete_message.assert_not_called()
        with mock.patch.object(b, "handle", side_effect=smtplib.SMTPResponseException(550, b"no such user")):
            b.poll_once()
        sqs.delete_message.assert_called_once()

    def test_queue_message_kept_on_connection_error(self):
        b, sqs, _ = make()
        sqs.receive_message.return_value = {"Messages": [{"Body": notification(["a@example.com"]), "ReceiptHandle": "h"}]}
        with mock.patch.object(b, "handle", side_effect=ConnectionRefusedError()):
            b.poll_once()
        sqs.delete_message.assert_not_called()
        self.assertGreater(b.last_poll_ok, 0)


class HealthTests(unittest.TestCase):
    def test_healthz_is_liveness_and_readyz_needs_successful_poll(self):
        import urllib.request, urllib.error
        from bridge import serve_health
        b, sqs, _ = make()
        server = serve_health(b, 0)
        port = server.server_address[1]

        def status(path):
            try:
                return urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=3).status
            except urllib.error.HTTPError as e:
                return e.code
        self.assertEqual(status("/healthz"), 200)
        self.assertEqual(status("/readyz"), 503)
        sqs.receive_message.return_value = {}
        b.poll_once()
        self.assertEqual(status("/readyz"), 200)
        self.assertEqual(status("/nope"), 404)
        server.shutdown()


if __name__ == "__main__":
    unittest.main()
