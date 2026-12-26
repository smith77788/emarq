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

## MINT channel autopublishing

In **Administration → Channel**, connect a channel you own, choose its time
zone and one to three publication times, resume the channel, and enable MINT
autopublishing. This is a separate opt-in from draft automation in Content
Studio. Once active it uses the connected channel only, and replaces the
editor's old templated slots. The channel pause and broadcast emergency stop
also stop new MINT posts. External sources and the separate results autopost
scheduler have their own controls.

The cycle starts with a way into the app, follows with a lesson about markets
or reading results, shows practical steps for copy trading, and includes an
invitation post. The artwork changes layout, accent and scene crop, and the
headline, educational angle and edition date change with the schedule. New
versions are composed locally from original MINT scenes and a Russian or
English editorial library. No model subscription or broker trade data is
needed. The library is finite and its themes recur over time.

If the existing channel settings contain a valid promo code, percentage,
terms and an explicit expiration date, the next eligible market slot can
publish it instead of the lesson. An offer is reserved once per channel for
that code and expiration. The scheduler skips expired offers before sending.
The CTA opens the MINT bot, where a signed-in lead can open the deposit form.
The post explains that the reader must enter the code. Dates with no exact
time do not generate hourly countdowns.

Links use the existing `bbch_<post_id>` source attribution. The channel
dashboard reports unique starts and first-touch registrations and first
deposits confirmed by provider postbacks after a start. It does not count
channel impressions. Uncertain deliveries pause the queue instead of
resending a potentially published message. An explicit Telegram rate limit
retries the same slot within its normal publication window.

### Posts grounded in the MINT cabinet

The automatic sequence can send a five-image overview of Digital Options,
Forex, Futures and Predictions, or a five-image guide to copy trading. The
guides use the actual cabinet modes and copy sizing choices. Copy trading
content explicitly describes the real account requirement. Referral content
uses MINT's reward event, a confirmed first deposit by a referred user.
References to broker features, for example MT5 or a particular leverage or
payout, need verified material for a separate announcement.

The album is followed by a reply with tracked buttons because Telegram's
album method accepts no keyboard. Each market button opens the bot, which
presents a private Mini App button for the selected mode. The destination
survives an intervening verified registration. Visits still count once per
post and lead. Opening a mode never submits a trade.

If an album is accepted but its button message fails, treat the slot as
uncertain and review the channel. Telegram can accept one part independently,
so retrying the whole post can publish a duplicate album.

For an immediate publication, use **Channel → Publish the next post now**.
The owner confirms the channel and the scheduled slot. The post consumes that
slot, so the automatic queue cannot send it again. This action also works with
the autopublishing toggle off. The connected channel must be enabled and the
global broadcast stop must be clear.

An additional bot owner can operate the existing connection after Telegram
confirms posting rights for that account and the bot. This does not replace
the saved channel or change its registered owner.

When MINT autopublishing is enabled, the operational queue hides previously
seeded legacy templates. They stay in storage. Owner drafts still appear
with their complete text. Use **Preview the next post** or open a queued MINT
post to inspect the banner or album, the complete caption, and button labels.
A preview makes no Telegram publication request.
