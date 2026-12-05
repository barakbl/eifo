# Chat: hosted (paid) models per member

Everyone keeps the free local model. A member whose `members.chat_tier` is
`paid` gets the profile named in `[chat.tiers]` (for example Claude through the
`anthropic` adapter) when that profile has its key; otherwise they get `active`.

## Turn on, in order

1. `uv sync --extra chat`, then set `EIFO_CHAT__KEYS__ANTHROPIC` (and
   `EIFO_CHAT__KEYS__USER_SALT`) in the server environment. Keys are read only
   from the environment.
2. Add the profile, `[chat.tiers]` and, if wanted, `[chat.fallbacks]` (see
   `config/eifo.example.toml`). A capable profile sets `advice = true` and
   `max_steps = 4`.
3. **Run the eval for the profile** (the runner from the evaluation ticket)
   before any member is given the tier.
4. Set a monthly spend limit in the provider's console, and
   `monthly_budget_micro_usd` on the profile for the in-app breaker
   (`eifo_api.chat.cost.over_budget`). The console limit is the hard stop.
5. Set `members.chat_tier = 'paid'` for the members who should get it.

## Privacy

- A hosted profile sends the member's messages and the tool results the model
  asked for to the provider. The profile's `provider` names them in the
  first-use notice; `Profile.notice_key` (provider and model) changes on a
  switch, so the notice shows again.
- The member's id and email are never sent. Only an HMAC of the id, salted with
  `EIFO_CHAT__KEYS__USER_SALT`, goes in `metadata.user_id` (via
  `ModelRequest.extra["user_id"]`); with no salt nothing is sent.
- The fallback profile is another provider and receives the same content, so its
  `provider` must be in the notice too.

## Required before members get a profile with a fallback

These are acceptance items for the turn loop (#199) and the notice (#204). Do
not turn on `[chat.tiers]` or `[chat.fallbacks]` for members until both hold:

- After each turn, read `FallbackModel.used` (build a fresh `FallbackModel` per
  turn, so concurrent turns do not share it), show the provider that actually
  answered, and price the turn with that profile's `ChatPrice`.
- The notice shows again when the fallback's `Profile.notice_key` differs from
  the one the member accepted, or the first-use notice names both the primary
  and the fallback provider. Until then, leave `[chat.fallbacks]` unset.
- The turn loop sets `ModelRequest.extra["user_id"]` from `salted_user_hash`.

## Money

`projected_cost_micro_usd(price, per_turn_usage, turns)` gives the projected cost
of a profile; spend is recorded per step with `cost_micro_usd`.
