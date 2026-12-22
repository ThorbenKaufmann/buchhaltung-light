-- Inventory of equipment and material (Inventarliste).
--
-- Every item carries a label "INVnnnn" as Code128. Numbers come from
-- inventory_no_seq; labels may be printed in advance as a series, so an item
-- can be created later under a number that was reserved by such a run.
--
-- Items are never deleted once they have a business meaning: a disposal sets
-- status 'disposed' with date and reason (GoBD). Changes go to audit_log.

CREATE SEQUENCE IF NOT EXISTS inventory_no_seq START 1 MAXVALUE 9999 NO CYCLE;

CREATE TABLE IF NOT EXISTS inventory_items (
    id                SERIAL PRIMARY KEY,
    inv_no            TEXT NOT NULL UNIQUE CHECK (inv_no ~ '^INV[0-9]{4}$'),
    name              TEXT NOT NULL,
    category          TEXT,
    manufacturer      TEXT,
    model             TEXT,
    serial_no         TEXT,
    location          TEXT,

    -- purchase  = bought by the UG
    -- private   = transferred from Thorben's private property
    -- sole_prop = transferred from the former sole proprietorship
    origin            TEXT NOT NULL DEFAULT 'purchase'
                      CHECK (origin IN ('purchase', 'private', 'sole_prop')),

    -- original acquisition (net), also known for transferred items
    acquisition_date  DATE,
    acquisition_value NUMERIC(12,2),

    -- transfer into the UG by sale: date and purchase price (net), which
    -- must be at arm's length; valuation_basis documents how it was found
    -- (replacement cost, dealer prices for used items, comparisons, links)
    transfer_date     DATE,
    transfer_value    NUMERIC(12,2),
    valuation_basis   TEXT,
    -- remaining book value in the sole proprietorship (seller side)
    seller_book_value NUMERIC(12,2),

    voucher_id        INTEGER REFERENCES vouchers(id),
    depreciation_id   INTEGER REFERENCES depreciations(id),

    status            TEXT NOT NULL DEFAULT 'active'
                      CHECK (status IN ('active', 'disposed')),
    disposal_date     DATE,
    disposal_reason   TEXT,

    last_seen         DATE,
    label_printed_at  TIMESTAMP,
    note              TEXT,
    created_at        TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMP NOT NULL DEFAULT NOW(),

    CHECK (status <> 'disposed' OR disposal_date IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS inventory_items_status_idx   ON inventory_items (status);
CREATE INDEX IF NOT EXISTS inventory_items_voucher_idx  ON inventory_items (voucher_id);

-- 2026-12-22: valuation fields for sales into the UG (existing databases)
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS valuation_basis   TEXT;
ALTER TABLE inventory_items ADD COLUMN IF NOT EXISTS seller_book_value NUMERIC(12,2);
