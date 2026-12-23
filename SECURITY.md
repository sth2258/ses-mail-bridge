# Security

Please report vulnerabilities privately through GitHub's "Report a vulnerability" (Security tab)
rather than in public issues.

Design notes:
- The bridge needs only `sqs:ReceiveMessage/DeleteMessage/ChangeMessageVisibility/GetQueueAttributes`
  on one queue and `s3:GetObject/DeleteObject` on one bucket prefix (see `aws/ses-inbound.yaml`).
- Raw messages stay encrypted in S3 until the lifecycle rule expires them (30 days by default),
  or are deleted right after delivery with `DELETE_FROM_S3=true`.
- `sl-postfix` port 25 never relays: it only accepts mail for the configured domains. Outbound relaying
  is limited to the internal submission port (10025) and `TRUSTED_NETWORKS`; never publish that port.
