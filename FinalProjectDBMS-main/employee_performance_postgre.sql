-- employee_performance_postgre.sql
-- PostgreSQL version of the employee performance system.
-- Assumes your tables are: users, orders, orderitems, menuitems (all lowercase).

-- 1) Results table to store daily employee performance
CREATE TABLE IF NOT EXISTS employee_scores_daily (
  work_day          DATE        NOT NULL,
  emp_id            INT         NOT NULL,
  orders_assigned   INT         NOT NULL,
  orders_completed  INT         NOT NULL,
  avg_speed_idx     NUMERIC(8,4),
  on_time_rate      NUMERIC(8,4),
  avg_start_lag_sec INT,
  perf_score        NUMERIC(6,1),
  PRIMARY KEY (work_day, emp_id)
);

-- 2) Function to compute and store scores for a given day
CREATE OR REPLACE FUNCTION compute_employee_scores(score_day DATE DEFAULT CURRENT_DATE)
RETURNS void
LANGUAGE plpgsql
AS $$
DECLARE
  speed_index_min          NUMERIC := 0.55;  -- lower clamp for speed index
  speed_index_max          NUMERIC := 1.35;  -- upper clamp for speed index
  start_lag_good_seconds   INT     := 300;   -- <= 5 minutes = good responsiveness
  start_lag_poor_seconds   INT     := 600;   -- >= 10 minutes = poor responsiveness
  on_time_grace_multiplier NUMERIC := 1.5;   -- on-time if actual <= 1.5 * expected
BEGIN
  -- Clear out any existing rows for that day
  DELETE FROM employee_scores_daily
  WHERE work_day = score_day;

  -- Insert fresh daily scores
  INSERT INTO employee_scores_daily
    (work_day, emp_id, orders_assigned, orders_completed,
     avg_speed_idx, on_time_rate, avg_start_lag_sec, perf_score)
  SELECT
    per_order.orderplacedat::date                         AS work_day,
    per_order.emp_id,
    COUNT(*)                                              AS orders_assigned,
    SUM((per_order.status IN ('READY','PICKED_UP'))::INT) AS orders_completed,
    ROUND(AVG(per_order.speed_index)::NUMERIC, 4)         AS avg_speed_idx,
    ROUND(AVG(per_order.on_time)::NUMERIC, 4)             AS on_time_rate,
    ROUND(AVG(per_order.start_lag_seconds))::INT          AS avg_start_lag_sec,

    -- Overall performance score: 60% speed + 30% on-time + 10% responsiveness
    ROUND(
      60 * LEAST(GREATEST(
              (AVG(per_order.speed_index) - speed_index_min)
              / NULLIF(speed_index_max - speed_index_min, 0), 0), 1)
      + 30 * COALESCE(AVG(per_order.on_time), 0)
      + 10 * LEAST(GREATEST(
              (start_lag_poor_seconds
                 - LEAST(COALESCE(AVG(per_order.start_lag_seconds),
                                  start_lag_poor_seconds),
                         start_lag_poor_seconds))
              / NULLIF(start_lag_poor_seconds - start_lag_good_seconds, 0), 0), 1)
    , 1) AS perf_score
  FROM (
    SELECT
      o.orderid,
      o.assignedemployeeuserid      AS emp_id,
      o.stationid,
      o.status,
      o.orderplacedat,

      -- timing parts
      (EXTRACT(EPOCH FROM (o.orderstartedat - o.orderplacedat)))::INT AS start_lag_seconds,
      (EXTRACT(EPOCH FROM (o.orderreadyat   - o.orderstartedat)))::INT AS retrieval_seconds,

      expected_by_order.expected_seconds,

      -- per-order speed index (expected / actual)
      CASE
        WHEN o.orderreadyat IS NULL
          OR o.orderstartedat IS NULL
          OR expected_by_order.expected_seconds IS NULL
          OR EXTRACT(EPOCH FROM (o.orderreadyat - o.orderstartedat)) <= 0
        THEN NULL
        ELSE expected_by_order.expected_seconds
             / EXTRACT(EPOCH FROM (o.orderreadyat - o.orderstartedat))
      END AS speed_index,

      -- per-order on-time flag (1 = on time, 0 = late, NULL = not measurable)
      CASE
        WHEN o.orderreadyat IS NOT NULL
          AND o.orderstartedat IS NOT NULL
          AND expected_by_order.expected_seconds IS NOT NULL
          AND EXTRACT(EPOCH FROM (o.orderreadyat - o.orderstartedat))
              <= on_time_grace_multiplier * expected_by_order.expected_seconds
        THEN 1
        WHEN o.orderreadyat IS NOT NULL
          AND o.orderstartedat IS NOT NULL
          AND expected_by_order.expected_seconds IS NOT NULL
          AND EXTRACT(EPOCH FROM (o.orderreadyat - o.orderstartedat))
              >  on_time_grace_multiplier * expected_by_order.expected_seconds
        THEN 0
        ELSE NULL
      END AS on_time

    FROM orders o
    LEFT JOIN (
      -- expected seconds per order = sum of item expected times * quantities
      SELECT
        oi.orderid,
        SUM(mi.expectedretrievalseconds * oi.quantity) AS expected_seconds
      FROM orderitems oi
      JOIN menuitems mi
        ON mi.itemid = oi.itemid
      GROUP BY oi.orderid
    ) AS expected_by_order
      ON expected_by_order.orderid = o.orderid
    WHERE o.assignedemployeeuserid IS NOT NULL
      AND o.orderplacedat::date = score_day
      AND o.status IN ('READY','PICKED_UP','CANCELLED')
  ) AS per_order
  GROUP BY per_order.orderplacedat::date, per_order.emp_id;
END;
$$;

-- 3) Helpful leaderboard query (you can run this directly in psql if you want)
--    SELECT * FROM admin_employee_leaderboard('2025-10-29');
CREATE OR REPLACE VIEW admin_employee_leaderboard AS
SELECT
  esd.work_day,
  esd.emp_id,
  u.name AS employee_name,
  esd.orders_completed,
  ROUND(esd.avg_speed_idx::NUMERIC, 3)      AS avg_speed_idx,
  ROUND(esd.on_time_rate * 100, 1)          AS on_time_pct,
  esd.avg_start_lag_sec,
  esd.perf_score
FROM employee_scores_daily esd
LEFT JOIN users u
  ON u.userid = esd.emp_id;
