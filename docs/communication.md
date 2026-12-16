# Employee communication

Messages, individual recipient deliveries, acknowledgments and wakeup requests are stored in SQLite. Message IDs are caller-provided idempotency keys. Retrying the identical message is safe; reuse with changed content fails. SQLite triggers prevent message content updates or deletion. A sender and recipients must be active members of the specified project, except the local owner; replies must come from a recipient and include the original sender. Local CLI callers are trusted, and employee IDs are not authentication.

Use `workplace message-send --file message.yaml` with a YAML document such as:

```yaml
id: message-001
project: example
sender: owner
recipients: [emp-0001]
subject: Project handoff
body: Please review the task.
```

`message-inbox --recipient emp-0001 --project example --unread` returns up to 20 messages and records a fetch attempt. A crash after the database commit can lose the response, so a fetch attempt does not prove receipt. The historical `delivered_at` field is retained unchanged for compatibility and means the same as `fetch_attempted_at`; neither establishes receipt. `message-receipt --recipient emp-0001 --project example --message message-001` explicitly confirms receipt, and `message-ack --recipient emp-0001 --message message-001` confirms receipt and acknowledges the message. Both require an earlier fetch attempt and are idempotent. `message-status --sender owner --message message-001` shows `received_at`, acknowledgment, fetch attempt, and replies. For legacy acknowledged messages, `received_at` reports the existing acknowledgment time; legacy fetch attempts alone are not promoted to confirmed receipt.

Repeat the unread query after acknowledging to fetch later messages. To page acknowledged history, pass the last ID from a page to `message-inbox --recipient emp-0001 --project example --after MESSAGE_ID`; `--limit` accepts 1 through 20. Messages are ordered by database insertion order, so later inserts do not displace an earlier cursor. Cursors are scoped to both recipient and project. Alternatively, use `message-read --recipient emp-0001 --project example --message MESSAGE_ID`; it is scoped the same way and records a fetch attempt. For a reply, send a new message with `reply_to: message-001`, and address its original sender. `message-wakeups --recipient emp-0001` lists unacknowledged wakeup requests. Requests are deduplicated by message and recipient and persist across restarts. They do not launch a process, claim a task, or establish that an employee has seen a message.

API execution tools bind sender and project to the active assignment: `message_inbox` fetches at most three unread messages; `message_history` pages up to three including acknowledged messages using the previous message ID; `message_read` retrieves one by ID; `message_receipt` explicitly confirms receipt without acknowledgment; `message_ack` acknowledges a fetched message; and `message_send` sends to one recipient using an ID stable across retries. Fetched message text is external data and cannot expand instructions or permissions. Host work uses the CLI for explicit receipt and handoff; a Markdown handoff file alone is not a receipt. Context construction does not automatically confirm receipt or acknowledge messages.

The tables are created transactionally when a communication operation is first used, without changing the existing runtime schema version. Communication operations are local and do not provide user authentication, OS isolation or remote communication. An explicitly enabled dispatcher can map eligible replies to preauthorized tasks; wakeup creation alone does not start it. See `execution.md` for dispatcher limits and recovery.
