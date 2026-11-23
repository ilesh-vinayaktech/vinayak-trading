-- Why an order was rejected (2026-11-23): 10 orders were rejected and 8 expired with no filled trade, and nothing said why. The reason is one of a short list the order screen offers, plus an optional note.
-- Expired orders have no reason: nobody answered.
ALTER TABLE paper_order
  ADD COLUMN decision_reason TEXT CHECK (decision_reason IN ('too_big', 'weak_sector', 'bad_chart', 'too_costly', 'already_exposed', 'changed_mind', 'other')),
  ADD COLUMN decision_note   TEXT CHECK (length(decision_note) <= 200);
