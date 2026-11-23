-- A strategy the owner wrote as JSON, registered, and saved beside the coded ones (kind 'definition'): `definition` holds a reference to its immutable registry row
-- (strategy_id, version, sha256, description). `hidden` takes a strategy out of the chart dropdown and the paper-trading picker without deleting anything.
ALTER TABLE strategy_config ADD COLUMN hidden boolean NOT NULL DEFAULT false;
ALTER TABLE strategy_config ADD COLUMN definition jsonb;
ALTER TABLE strategy_config ADD CONSTRAINT strategy_config_definition_check CHECK ((strategy_id = 'definition') = (definition IS NOT NULL));
