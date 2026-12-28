-- Synthetic legacy ledger seed for the RakeLoom benchmark; no real railway data.
USE legacy_yard;
DROP TABLE IF EXISTS legacy_ledger;
CREATE TABLE legacy_ledger (
  entry_key VARCHAR(64) PRIMARY KEY,
  entry_version BIGINT NOT NULL,
  wagon_id VARCHAR(64) NOT NULL,
  track_id VARCHAR(64) NOT NULL,
  amount_mm BIGINT NOT NULL,
  amount_kg BIGINT NOT NULL,
  status VARCHAR(16) NOT NULL DEFAULT 'posted',
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT INTO legacy_ledger(entry_key, entry_version, wagon_id, track_id, amount_mm, amount_kg, status) VALUES
  ('LG-0001', 3, 'W-L001', 'T1', 12000, 60000, 'posted'),
  ('LG-0002', 1, 'W-L002', 'T2', 14000, 80000, 'posted'),
  ('LG-0003', 7, 'W-L003', 'T1', 11000, 55000, 'posted'),
  ('LG-0004', 2, 'W-L004', 'T4', 16000, 70000, 'posted'),
  ('LG-0005', 5, 'W-L005', 'T3', 20000, 90000, 'posted'),
  ('LG-0006', 1, 'W-L006', 'T2', 9000, 40000, 'posted'),
  ('LG-0007', 9, 'W-L007', 'T1', 13000, 65000, 'void');