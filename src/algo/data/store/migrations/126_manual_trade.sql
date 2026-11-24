-- A manual buy with exit rules (2026-11-24). The owner buys one stock by hand and writes the conditions under which to be asked to sell it (price, previous-day low, an indicator...). The buy goes
-- through the normal approval path (the click is the owner's approval); when any exit condition holds, a PENDING sell order is proposed for exactly this trade's shares and the owner is asked
-- (portal, Telegram). Nothing is ever sold without that answer. `user_id` is the account key, as in paper_order.
CREATE TABLE manual_trade (
  trade_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        UUID NOT NULL REFERENCES paper_account(user_id),
  instrument_id  BIGINT NOT NULL REFERENCES instrument(instrument_id),
  qty            NUMERIC NOT NULL CHECK (qty > 0),
  conditions     JSONB NOT NULL,                       -- [{"left": "price", "op": "<", "right": "prev_low"}, ...]: any one holding proposes the sale
  status         TEXT NOT NULL DEFAULT 'WAITING' CHECK (status IN ('WAITING', 'OPEN', 'TRIGGERED', 'CLOSED', 'CANCELLED')),
  entry_order_id UUID NOT NULL REFERENCES paper_order(order_id),
  entry_price    NUMERIC,                              -- the fill, once the buy filled
  exit_order_id  UUID REFERENCES paper_order(order_id),
  trigger_detail TEXT,                                 -- which condition held and the numbers at that moment
  snooze_until   TIMESTAMPTZ,                          -- after a "no" to a sale, not asked again before this
  created_at     TIMESTAMPTZ NOT NULL,
  closed_at      TIMESTAMPTZ
);
CREATE INDEX manual_trade_active ON manual_trade (user_id, instrument_id) WHERE status IN ('WAITING', 'OPEN', 'TRIGGERED');
