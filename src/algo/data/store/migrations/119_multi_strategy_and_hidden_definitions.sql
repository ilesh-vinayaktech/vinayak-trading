-- A paper account can run several saved strategies at once: each decides on its own, and the daily run counts how many say buy (per stock) or sell (per held stock).
-- Empty (or one row) means the account runs the one strategy in paper_account.config_id as before.
CREATE TABLE paper_account_strategy (
  user_id   UUID NOT NULL REFERENCES paper_account(user_id) ON DELETE CASCADE,
  config_id UUID NOT NULL REFERENCES strategy_config(config_id),
  PRIMARY KEY (user_id, config_id)
);
-- A generated strategy definition the owner hid from the Strategy definitions list (the definition itself is insert-only and stays).
CREATE TABLE definition_hidden (
  strategy_id TEXT NOT NULL,
  version     INTEGER NOT NULL,
  PRIMARY KEY (strategy_id, version),
  FOREIGN KEY (strategy_id, version) REFERENCES strategy_definition (strategy_id, version)
);
