# 0804 Health alerts: chosen channels, grouped, at least one required

- Date: 2026-12-19
- Task: K-901

## Context

On 2026-12-19 the health check found 41 sources behind target or failing and sent nothing: no
channel was set on the worker. Setting one under decision 0019 would have sent 41 messages on
each channel at once. The owner decided the same day:

- Health alerts go by email and Slack.
- They must not double-alert by default, but sending to every channel is a choice.
- At least one channel is required.
- The choice is a worker setting, not a page in the app.

## Decision

This amends items 4 to 6 of decision 0019.

1. **Slack.** `HEALTH_SLACK_WEBHOOK_URL` posts through the shared Slack driver
   (`notify.slack.post_message`), so `SLACK_DRIVER` and its test allow-list apply. The text is
   plain, with mentions off.
2. **Choice of channels.** `HEALTH_ALERT_CHANNELS` is a comma list in priority order (slack,
   email, ntfy, discord).
   - Blank or unset means every configured channel, in the order slack, email, ntfy, discord.
   - A blank value of any setting counts as unset.
3. **Delivery.** `HEALTH_ALERT_DELIVERY` is `first` (the default) or `all`.
   - `first`: each incident's alert goes to the first channel that takes it. The next channel
     is tried only when a send fails. An incident already alerted somewhere is not alerted again
     on another channel.
   - `all`: every chosen channel gets it. A channel that failed is retried alone at the next
     check.
   - Either way, a recovery goes only where the alert went.
4. **At least one channel.** These are configuration errors:
   - no channel set;
   - a listed channel without its setting;
   - an unknown name or delivery value;
   - in production (`KESTREL_ENV=production`), Slack or email chosen while `SLACK_DRIVER` or
     `EMAIL_DRIVER` is `outbox`. An outbox send never leaves the host, but `first` would count
     it and never fall back.

   On a configuration error the check still writes the snapshot and incidents, so `/health`
   stays right. It sends nothing, prints the error and the list of sources behind target to
   `health.log`, and exits 1. No message names a secret.
5. **Grouping.** After the snapshot and incidents are committed, each check sends at most one
   alert message and one recovery message per channel.
   - Sources are sorted by label. A message lists up to 25, then "and N more" and the health
     page link.
   - A Discord message over its 2,000-character limit drops lines from the middle of the list,
     never the count or the link.
   - A single incident keeps its own subject and email key. A group's email key is a SHA-256
     digest of the sorted identities of every incident in it, so a retry sends the same key.
6. **Coverage digest.** The nightly coverage digest (K-175) keeps its own channels: ntfy,
   Discord and email, through `channels_from_env`. The health Slack webhook is added only by
   `alert_settings`, so the digest never posts to it.
7. **Spec section 12.** The spec says an alert goes to the team's Discord. The team has no
   Discord channel. Per the owner's choice above, Discord is now one optional channel among
   four. A configured Discord gets every alert only under `all`, or when it is listed first.

## Consequence

- The worker needs `HEALTH_ALERT_EMAIL_TO` and/or `HEALTH_SLACK_WEBHOOK_URL`, with
  `EMAIL_DRIVER=resend` and `SLACK_DRIVER=webhook`. `infra/worker/bootstrap.sh` writes the new
  keys.
- The first check after setup sends one grouped message per channel for everything already
  open, instead of one message per source.
- A crash between a send and its record can repeat a push. A repeated email is deduplicated by
  its key only while the group is unchanged.
