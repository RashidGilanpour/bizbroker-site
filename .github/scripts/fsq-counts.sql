-- Foursquare Open Source Places -> per-ZIP, per-category counts for the Market Map.
-- build-fsq.sh fills in PARQUET_GLOB and STATE_FILTER before running this.

CREATE OR REPLACE TABLE src AS
  SELECT region,
         postcode[1:5]                  AS zip,
         fsq_category_labels            AS cats,
         TRY_CAST(date_created AS DATE) AS dc,
         TRY_CAST(date_closed  AS DATE) AS dx
  FROM read_parquet('PARQUET_GLOB')
  WHERE country = 'US'
    AND regexp_matches(region, '^[A-Z]{2}$')
    AND regexp_matches(postcode, '^[0-9]{5}')
    -- STATE_FILTER
;

CREATE OR REPLACE TABLE counts AS
  SELECT region, zip, 'ALL' AS cat,
    count(*) FILTER (WHERE dx IS NULL)                                                 AS open,
    count(*) FILTER (WHERE dx IS NULL AND dc >= current_date - INTERVAL 12 MONTH)      AS opened12,
    count(*) FILTER (WHERE dx IS NOT NULL AND dx >= current_date - INTERVAL 12 MONTH)  AS closed12
  FROM src GROUP BY 1, 2
  UNION ALL
  SELECT region, zip, cat,
    count(*) FILTER (WHERE dx IS NULL),
    count(*) FILTER (WHERE dx IS NULL AND dc >= current_date - INTERVAL 12 MONTH),
    count(*) FILTER (WHERE dx IS NOT NULL AND dx >= current_date - INTERVAL 12 MONTH)
  FROM (SELECT region, zip, unnest(cats) AS cat, dc, dx FROM src WHERE cats IS NOT NULL)
  GROUP BY 1, 2, 3;

DELETE FROM counts WHERE open + opened12 + closed12 = 0;
DROP TABLE src;

SELECT region, count(*) AS rows, sum(open) FILTER (WHERE cat = 'ALL') AS open_places
FROM counts GROUP BY 1 ORDER BY 1;
