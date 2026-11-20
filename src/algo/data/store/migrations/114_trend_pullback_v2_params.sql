-- trend_pullback v2 sells only on a strong sell signal (algo/strategies/hold_strong.py), so its exit_rsi setting is gone and the strategy refuses it.
-- Saved configs and paper accounts that carry it lose that one key; every other setting is kept.
UPDATE strategy_config SET params = params - 'exit_rsi' WHERE strategy_id = 'trend_pullback' AND params ? 'exit_rsi';
UPDATE paper_account   SET params = params - 'exit_rsi' WHERE strategy_id = 'trend_pullback' AND params ? 'exit_rsi';
