-- Price alerts (2026-11-25). A portal user writes conditions on one stock (the same language as the manual buy's exit rules, without the operands that need a buy). When ANY holds during the
-- session the alert turns TRIGGERED once and the user is told (portal, Telegram); they re-arm it to be told again. An alert never creates an order.
CREATE TABLE price_alert (
  alert_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id        UUID NOT NULL REFERENCES portal_user(user_id),
  instrument_id  BIGINT NOT NULL REFERENCES instrument(instrument_id),
  conditions     JSONB NOT NULL,                       -- [{"left": "price", "op": "<", "right": "prev_low"}, ...]: any one holding fires the alert
  status         TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'TRIGGERED')),
  trigger_detail TEXT,                                 -- which condition held and the numbers at that moment
  created_at     TIMESTAMPTZ NOT NULL,
  triggered_at   TIMESTAMPTZ
);
CREATE INDEX price_alert_user ON price_alert (user_id, instrument_id);
CREATE INDEX price_alert_active ON price_alert (instrument_id) WHERE status = 'ACTIVE';
