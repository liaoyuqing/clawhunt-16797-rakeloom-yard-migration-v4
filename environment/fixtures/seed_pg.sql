-- Synthetic yard seed: tracks and shunting locos. No real railway data.
INSERT INTO tracks(id, length_mm, weight_kg) VALUES
  ('T1', 60000, 300000),
  ('T2', 15000, 90000),
  ('T3', 100000, 100000),
  ('T4', 40000, 200000)
ON CONFLICT (id) DO NOTHING;
INSERT INTO locos(id, name) VALUES
  ('L1', 'DF7-0101'),
  ('L2', 'DF7-0102')
ON CONFLICT (id) DO NOTHING;
