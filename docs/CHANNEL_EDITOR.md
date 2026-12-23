# BinoDex App channel editor

The running MINT bot owns a local editorial scheduler; no ChatGPT scheduled task,
external account password, paid LLM subscription or broker key is required.
This first version uses 23 curated Russian editorial scenarios and owner drafts,
not a connected generative language model. It never presents simulated profits,
invented reviews or a model's confidence as verified real trading results.

## Connect once

Telegram channel creation requires the owner's Telegram user account. Create a
channel titled **BinoDex App | Trading Lab**, then use `/channel` in the bot from a
configured `ADMIN_IDS` account. The native picker requests an owner-created channel
and bot publish/edit permissions. The server independently verifies channel type,
creator ownership and the bot's current publishing rights. Older clients can add
the bot as administrator, then use `/channel_connect @channel_username`.

Selecting the channel enables the authorized editor: a welcome post is queued and
pinned, followed by posts at **10:00 and 18:00 Europe/Kyiv**. Permissions do not
include deleting messages, inviting people or promoting other admins. Existing
channels' titles/photos/descriptions are not silently overwritten.

Suggested description: BinoDex App: учебные разборы, механика торговли и проверенные
обновления приложения. Начать: @BLACK_ORBIS_BOT.

## Editorial controls

- `/channel`: status, queue/previews, publish now, pause/resume and campaign counts.
- `/channel_schedule Europe/Kyiv 10:00,18:00`: IANA timezone and 1–3 daily slots.
- `/channel_post text`: custom draft, published only by pressing its publish button.
- Photo/video with caption `/channel_media text`: a draft using that actual upload.
- Unknown delivery: review the channel, acknowledge it in the queue, then resume.
  Acknowledging never sends it again or labels it as a confirmed successful send.

Future template posts are kept 14 days ahead, replenished hourly and idempotently.
Missed posts older than two hours are skipped, not dumped after downtime. SQLite
claims prevent concurrent sends of the same entry. A crash during delivery leaves
an uncertain entry and pauses the editor. Explicit Telegram rate limits defer a
rejected request. Permission/format rejections pause; transport errors are not
blindly retried. The channel owner receives a private operational notice.

Post-specific deep links use `bbch_<post_id>`. Starts are recorded for sent posts
only, once per Telegram user per post. Counts mean bot starts, not channel views,
subscriptions, deposits or profit. First-touch attribution in the original lead
funnel remains intact. Public posts contain no private user identifiers.

The editor publishes useful tutorials, product introductions and sharing links;
organic subscriber growth is not guaranteed. No mass DMs, account impersonation,
unsolicited cross-posting or purchased ads are performed.

## Storage and checks

Additive `editor_channel`, `editor_post` and `editor_visit` tables share the durable
MINT database. They do not change trading balances, keys or the legacy Bybit ledger.
The editor's registration middleware exemption applies only to `ed:` callbacks
from existing configured admins; normal application registration gates remain.

Regression contracts cover duplicate claims, restart recovery, pause, queue
rebuilding, timezone slots, channel ownership, campaign deduplication, real upload
file IDs and ambiguous/explicit failures. The actual dispatcher smoke covers
`/channel` and editorial callbacks before broker registration.

Until the owner selects a channel, no external channel posts are sent and the
editor has no target. Channel creation/connection and actual channel delivery
must be verified after that user-account step.
