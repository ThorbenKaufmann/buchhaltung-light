-- Stocktakes (Inventur) of the items in inventory_items (sql/inventory.sql).
--
-- One row per stocktake, one line per item that was confirmed in it. Finishing
-- a stocktake writes a line with found = FALSE for every item not confirmed,
-- so the result stays fixed when the inventory list changes later.

CREATE TABLE IF NOT EXISTS stocktakes (
    id           SERIAL PRIMARY KEY,
    name         TEXT NOT NULL,
    key_date     DATE NOT NULL,              -- balance sheet date (Stichtag)
    started_at   TIMESTAMP NOT NULL DEFAULT NOW(),
    finished_at  TIMESTAMP
);

-- Only one stocktake can be open at a time.
CREATE UNIQUE INDEX IF NOT EXISTS stocktakes_one_open_idx
    ON stocktakes ((TRUE)) WHERE finished_at IS NULL;

CREATE TABLE IF NOT EXISTS stocktake_lines (
    id            SERIAL PRIMARY KEY,
    stocktake_id  INTEGER NOT NULL REFERENCES stocktakes(id),
    item_id       INTEGER NOT NULL REFERENCES inventory_items(id),
    found         BOOLEAN NOT NULL,
    location      TEXT,
    condition     TEXT CHECK (condition IN ('ok', 'damaged', 'defective')),
    note          TEXT,
    recorded_at   TIMESTAMP NOT NULL DEFAULT NOW(),

    UNIQUE (stocktake_id, item_id),
    CHECK (NOT found OR (location IS NOT NULL AND condition IS NOT NULL))
);
