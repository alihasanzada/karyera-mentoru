# Admin access and audit trail

Admin access starts with zero grants. Grant each permission independently.

| Role | Endpoint | Access |
|---|---|---|
| `support_viewer` | `POST /api/admin/support/summary` | Counts by report category |
| `support_queue_reader` | `POST /api/admin/support/queue` | Paginated IDs, category, creation time and triage status |
| `support_triager` | `PUT /api/admin/support/{id}/status` | Change status to `open`, `in_review` or `resolved` |

Every successful read records operator ID, action and UTC timestamp. A status change also records the report ID and previous and new status. Repeating an unchanged status leaves the audit trail as-is. Queue endpoints expose no report bodies, email addresses, CVs or conversations.

## Grant and revoke access

Use a dedicated, approved operator account. Have it enroll an authenticator. A trusted database operator grants access after verifying the chosen account's immutable user ID in the intended environment. There is no public role-assignment endpoint.

```sql
INSERT INTO admin_grants (user_id, role) VALUES (<verified_user_id>, 'support_viewer');
```

To revoke, remove that grant in the intended environment.

```sql
DELETE FROM admin_grants WHERE user_id = <verified_user_id> AND role = 'support_viewer';
```

Account deletion and email changes revoke the grant. Administrative audit events retain the account ID after deletion so an operator can still investigate prior access. The live audit table retains records for 90 days by default. Configure `ADMIN_AUDIT_RETENTION_DAYS` to use an approved period. The local maintenance task purges older rows hourly. Apply the backup retention policy separately. Restrict audit and platform log access to authorized operators.

## Monitoring

The running app logs one aggregate count per event type per maintenance interval when activity occurs. Check `security_events` in the deployment logs for denied admin access, rejected sign-in and verification attempts, API throttles and oversized request bodies. These events contain no request paths, identifiers, credentials or CV content. The app also removes query strings from API access logs, including mentor searches and OAuth callbacks. Route error-level `security_alert` entries from the app logs to the team's authorized alert destination. Each entry includes an event name, count, window and suggested action.

| Alert | Trigger in the last five minutes | Response |
|---|---|---|
| `login_rejected` | 20 rejections across at least three distinct minutes | Check sign-in traffic and existing request limits. |
| `admin_denied` | Five denials | Verify operator grants and recent authentication. |
| `gemini_account_limit` | Six per-account budget denials | Check whether aggressive retries or normal traffic drove the limit. |
| `gemini_global_limit` | First shared-budget denial | Check provider usage and confirm any quota change with the API owner. |

The app emits alerts on its maintenance interval and suppresses repeats of the same alert for 15 minutes per worker. This state is in memory. For direct delivery, set `SECURITY_ALERT_WEBHOOK_URL` in the deployment secret store to an approved HTTPS handler that accepts a JSON POST with `event`, `count`, `window_minutes` and `action`. Leave it empty for log-only alerts. The handler is not followed through redirects. Delivery failures are logged without the URL. Verify end-to-end delivery in staging before relying on it.

## Sign-in requirements

Enable email OTP for the deployment. The operator must sign in through both email OTP and the enrolled authenticator. The privileged window lasts for the first 15 minutes after successful sign-in. A backup code can recover ordinary account access. For privileged access, sign in with the authenticator. The server checks the role and active session on each request.

There is no admin frontend in this batch. Future admin actions each need an explicit permission and an audit event. Keep private CVs and conversations outside routine admin access.
