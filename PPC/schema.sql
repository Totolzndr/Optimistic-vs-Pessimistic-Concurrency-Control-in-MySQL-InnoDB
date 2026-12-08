CREATE DATABASE IF NOT EXISTS bench;
USE bench;

DROP TABLE IF EXISTS inventory;
CREATE TABLE inventory (
  id      INT    PRIMARY KEY,
  stock   BIGINT NOT NULL,
  version BIGINT NOT NULL
) ENGINE=InnoDB;

-- 1000 products, huge initial stock so it never reaches zero (id 1 = hot product)
INSERT INTO inventory (id, stock, version)
WITH RECURSIVE seq AS (
  SELECT 1 AS n UNION ALL SELECT n + 1 FROM seq WHERE n < 1000
)
SELECT n, 1000000000, 0 FROM seq;