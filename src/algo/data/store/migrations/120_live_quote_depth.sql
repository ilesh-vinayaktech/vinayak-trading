-- Market depth (the best five bids and offers and the book totals) from Kite's full packets, replaced in place with the quote.
-- NULL until a full packet with a non-empty book arrives.
ALTER TABLE live_quote ADD COLUMN depth JSONB;
