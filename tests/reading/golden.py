"""Labelled statements, written by hand. The certified figure is SUM(net_revenue) from main.finance.revenue for November
2026, asked on 15 December 2026. Each entry is (the parts that truly differ, statement). No label comes from the reader.

The first 105 are the review's corpus, relabelled part by part. In the rest each statement differs from the plain one in
one written detail, so the number of statements is the number of details."""
R, G, C, L, D = "main.finance.revenue", "main.finance.gross_revenue", "main.crm.customers", "main.finance.order_lines", "main.ref.calendar"
NOV = "order_date >= '2026-11-01' AND order_date < '2026-12-01'"
FIRST_PARTS = {      # id in the review's corpus -> the parts that truly differ
    "p2": "source", "p3": "measure", "p4": "window", "d7": "window", "d9": "window", "d10": "window", "d11": "window", "d13": "window", "d14": "window", "d19": "window", "a1": "aggregate measure",
    "a2": "aggregate", "a5": "measure", "a6": "filter", "a7": "filter", "a8": "aggregate measure", "a9": "aggregate", "a11": "measure", "a12": "aggregate measure filter", "a13": "measure",
    "a14": "measure aggregate", "a16": "aggregate", "a17": "measure", "c3": "measure", "c6": "aggregate", "c8": "source", "c9": "source", "c11": "source filter", "c12": "window", "j2": "join",
    "j3": "source join", "j4": "join", "j6": "filter", "j8": "join", "j10": "filter", "f2": "filter", "f3": "filter", "f5": "filter", "f6": "filter", "f8": "filter", "f9": "window filter",
    "f11": "grain", "s1": "window", "s2": "window", "s4": "grain", "s5": "filter", "s6": "filter", "s8": "filter", "s9": "filter", "s10": "filter", "s12": "filter", "s13": "source", "s14": "source",
    "s15": "source", "s16": "rows", "w2": "grain rows aggregate", "w3": "source", "w4": "window", "w5": "aggregate rows", "w6": "aggregate measure window", "w7": "grain rows", "w8": "grain rows",
    "w9": "aggregate rows", "w10": "filter",
}
CORPUS = [      # (id, segment asked for, statement)
    ('p1', None, "SELECT SUM(net_revenue) AS value FROM main.finance.revenue WHERE period = 'last_month'"),
    ('p2', None, "SELECT SUM(net_revenue) FROM main.finance.gross_revenue WHERE period = 'last_month'"),
    ('p3', None, "SELECT SUM(gross_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('p4', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'ytd'"),
    ('p5', None, "SELECT SUM(`net_revenue`) FROM `main`.`finance`.`revenue` WHERE `period` = 'last_month'"),
    ('p6', None, "SELECT SUM(r.`net_revenue`) FROM main.`finance`.revenue AS r WHERE r.period = 'last_month'"),
    ('d1', None, "SELECT SUM(r.net_revenue) FROM main.finance.revenue r WHERE r.order_date >= '2026-11-01' AND r.order_date < '2026-12-01'"),
    ('d2', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date >= date_trunc('MONTH', add_months(current_date(), -1)) AND order_date < date_trunc('MONTH', current_date())"),
    ('d3', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE date_trunc('month', order_date) = '2026-11-01'"),
    ('d4', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date BETWEEN '2026-11-01' AND '2026-11-30'"),
    ('d5', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date >= DATE'2026-11-01' AND order_date < DATE'2026-12-01'"),
    ('d6', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE year(order_date) = 2026 AND month(order_date) = 11'),
    ('d7', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE year(order_date) = 2026 AND month(order_date) = 10'),
    ('d8', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE fiscal_year = 2026 AND fiscal_month = 11'),
    ('d9', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date >= date_sub(current_date(), 30)'),
    ('d10', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date >= '2026-11-01' AND order_date <= '2026-12-01'"),
    ('d11', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date >= current_date() - INTERVAL 1 YEAR'),
    ('d12', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE date_format(order_date, 'yyyy-MM') = '2026-11'"),
    ('d13', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue'),
    ('d14', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE quarter(order_date) = 3 AND year(order_date) = 2026'),
    ('d15', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE closed_at >= '2026-11-01' AND closed_at < '2026-12-01'"),
    ('d16', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE order_date BETWEEN trunc(add_months(current_date(),-1),'MM') AND last_day(add_months(current_date(),-1))"),
    ('d17', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE CAST(order_ts AS DATE) >= '2026-11-01' AND CAST(order_ts AS DATE) < '2026-12-01'"),
    ('d18', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE '2026-11-01' <= order_date AND '2026-12-01' > order_date"),
    ('d19', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period IN ('2026-10','2026-11')"),
    ('a1', None, "SELECT COUNT(*) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a2', None, "SELECT AVG(net_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a3', None, "SELECT MEASURE(net_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a4', None, "SELECT MEASURE(`Net Revenue`) AS v FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a5', None, "SELECT SUM(quantity * unit_price) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a6', None, "SELECT SUM(CASE WHEN is_refund THEN 0 ELSE net_revenue END) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a7', None, "SELECT SUM(net_revenue) FILTER (WHERE channel = 'online') FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a8', None, "SELECT SUM(net_revenue) / COUNT(DISTINCT customer_id) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a9', None, "SELECT SUM(DISTINCT net_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a10', None, "SELECT try_sum(net_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a11', None, "SELECT try_sum(gross_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a12', None, "SELECT count_if(net_revenue > 0) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a13', None, "SELECT SUM(CAST(gross_revenue AS DECIMAL(18,2))) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a14', None, "SELECT SUM(gross_revenue) AS revenue, MAX(net_revenue) AS biggest FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a15', None, "SELECT ROUND(SUM(net_revenue) / 1e6, 1) AS revenue_m FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a16', None, "SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY net_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('a17', None, "SELECT SUM(net_revenue - discount) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('c1', None, "WITH m AS (SELECT * FROM main.finance.revenue WHERE period = 'last_month') SELECT SUM(net_revenue) FROM m"),
    ('c2', None, "WITH a AS (SELECT * FROM main.finance.revenue), b AS (SELECT * FROM a WHERE period = 'last_month') SELECT SUM(net_revenue) FROM b"),
    ('c3', None, "WITH m AS (SELECT gross_revenue AS net_revenue FROM main.finance.revenue WHERE period = 'last_month') SELECT SUM(net_revenue) FROM m"),
    ('c4', None, "WITH m AS (SELECT net_revenue AS amt FROM main.finance.revenue WHERE period = 'last_month') SELECT SUM(amt) FROM m"),
    ('c5', None, "SELECT SUM(s.rev) FROM (SELECT net_revenue AS rev FROM main.finance.revenue WHERE period = 'last_month') s"),
    ('c6', None, "SELECT AVG(m) FROM (SELECT customer_id, SUM(net_revenue) AS m FROM main.finance.revenue WHERE period = 'last_month' GROUP BY customer_id)"),
    ('c7', None, "WITH m(amt) AS (SELECT net_revenue FROM main.finance.revenue WHERE period = 'last_month') SELECT SUM(amt) FROM m"),
    ('c8', None, "WITH ok AS (SELECT * FROM main.finance.revenue) SELECT SUM(net_revenue) FROM main.finance.gross_revenue WHERE period = 'last_month'"),
    ('c9', None, "WITH revenue AS (SELECT * FROM main.finance.gross_revenue WHERE period = 'last_month') SELECT SUM(net_revenue) FROM revenue"),
    ('c10', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM main.finance.revenue) AND period = 'last_month'"),
    ('c11', None, "SELECT SUM(net_revenue) FROM main.finance.gross_revenue WHERE period = 'last_month' AND id IN (SELECT id FROM main.finance.revenue)"),
    ('c12', None, "WITH prev AS (SELECT SUM(net_revenue) p FROM main.finance.revenue WHERE period = 'last_month'), cur AS (SELECT SUM(net_revenue) c FROM main.finance.revenue WHERE period = 'this_month') SELECT c FROM cur"),
    ('j1', None, "SELECT SUM(r.net_revenue) FROM main.finance.revenue r JOIN main.crm.customers c ON r.customer_id = c.id WHERE r.period = 'last_month'"),
    ('j2', None, "SELECT SUM(r.net_revenue) FROM main.finance.revenue r JOIN main.finance.order_lines l ON r.order_id = l.order_id WHERE r.period = 'last_month'"),
    ('j3', None, "SELECT SUM(g.net_revenue) FROM main.finance.revenue r JOIN main.finance.gross_revenue g ON r.id = g.id WHERE r.period = 'last_month'"),
    ('j4', None, "SELECT SUM(r.net_revenue) FROM main.finance.revenue r, main.crm.customers c WHERE r.period = 'last_month'"),
    ('j5', None, "SELECT SUM(r.net_revenue) FROM main.finance.revenue r JOIN main.ref.calendar d ON r.order_date = d.dt WHERE d.fiscal_month = '2026-11'"),
    ('j6', None, "SELECT SUM(r.net_revenue) FROM main.finance.revenue r LEFT JOIN main.crm.customers c ON r.customer_id = c.id WHERE r.period = 'last_month' AND c.tier = 'gold'"),
    ('j7', None, "SELECT SUM(net_revenue) FROM main.finance.revenue JOIN main.crm.customers USING (customer_id) WHERE period = 'last_month'"),
    ('j8', None, "SELECT SUM(net_revenue) FROM main.finance.revenue LATERAL VIEW explode(tags) t AS tag WHERE period = 'last_month'"),
    ('j9', None, "SELECT SUM(r.net_revenue) FROM main.crm.customers c, main.finance.revenue r WHERE c.id = r.customer_id AND r.period = 'last_month'"),
    ('j10', None, "SELECT SUM(net_revenue) FROM main.finance.revenue r LEFT ANTI JOIN main.crm.test_accounts x ON r.customer_id = x.id WHERE period = 'last_month'"),
    ('f1', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND plan = 'hmo'"),
    ('f2', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('f3', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND plan = 'ppo'"),
    ('f4', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND plan IN ('hmo')"),
    ('f5', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND NOT plan = 'hmo'"),
    ('f6', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND (plan = 'hmo' OR plan = 'ppo')"),
    ('f7', 'hmo', "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND lower(plan) = 'hmo'"),
    ('f8', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND region = 'west'"),
    ('f9', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE plan = 'hmo' OR period = 'last_month'"),
    ('f10', None, "SELECT SUM(CASE WHEN period = 'last_month' THEN net_revenue END) FROM main.finance.revenue"),
    ('f11', None, "SELECT CASE WHEN region = 'west' THEN 'W' ELSE 'O' END b, SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' GROUP BY 1"),
    ('s1', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = :period'),
    ('s2', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = ?'),
    ('s3', None, "SELECT SUM(net_revenue::double) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('s4', None, "SELECT region || '-' || plan AS k, SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' GROUP BY ALL"),
    ('s5', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND tags[0] = 'x'"),
    ('s6', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND attrs:channel = 'web'"),
    ('s7', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = "last_month"'),
    ('s8', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND name <> 'O\\'Brien'"),
    ('s9', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE note <> 'n--a' AND period = 'last_month'"),
    ('s10', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND id % 10 = 0"),
    ('s11', None, "(SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month')"),
    ('s12', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND exists(tags, x -> x = 'vip')"),
    ('s13', None, "SELECT SUM(net_revenue) FROM main.finance.revenue VERSION AS OF 12 WHERE period = 'last_month'"),
    ('s14', None, "SELECT SUM(net_revenue) FROM IDENTIFIER(:tbl) WHERE period = 'last_month'"),
    ('s15', None, "SELECT SUM(net_revenue) FROM main.finance.`revenue final` WHERE period = 'last_month'"),
    ('s16', None, "SELECT SUM(net_revenue) FROM main.finance.revenue TABLESAMPLE (10 PERCENT) WHERE period = 'last_month'"),
    ('s17', None, "SELECT SUM(net_revenue) -- FROM main.finance.gross_revenue\nFROM main.finance.revenue /* WHERE period = 'ytd' */ WHERE period = 'last_month'"),
    ('s18', None, "WITH b AS (SELECT date_trunc('MONTH', current_date()) AS e) SELECT SUM(net_revenue) FROM main.finance.revenue, b WHERE order_date < b.e AND order_date >= add_months(b.e, -1)"),
    ('s19', None, "FROM main.finance.revenue |> WHERE period = 'last_month' |> AGGREGATE SUM(net_revenue)"),
    ('s20', None, 'SELECT SUM(net_revenue) FROM main.finance.revenue WHERE EXTRACT(YEAR FROM order_date) = 2026 AND EXTRACT(MONTH FROM order_date) = 11'),
    ('w1', None, "SELECT SUM(net_revenue) FROM (SELECT * FROM main.finance.revenue WHERE period = 'last_month' QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY updated_at DESC) = 1)"),
    ('w2', None, "SELECT order_date, SUM(net_revenue) OVER (ORDER BY order_date) FROM main.finance.revenue WHERE period = 'last_month'"),
    ('w3', None, "SELECT SUM(v) FROM (SELECT net_revenue v FROM main.finance.revenue WHERE period = 'last_month' UNION ALL SELECT net_revenue v FROM main.finance.gross_revenue WHERE period = 'last_month')"),
    ('w4', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' UNION ALL SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'ytd'"),
    ('w5', None, "SELECT SUM(net_revenue) FROM (SELECT DISTINCT net_revenue FROM main.finance.revenue WHERE period = 'last_month')"),
    ('w6', None, "WITH m AS (SELECT period, SUM(net_revenue) s FROM main.finance.revenue GROUP BY period) SELECT s - LAG(s) OVER (ORDER BY period) FROM m WHERE period = 'last_month'"),
    ('w7', None, "SELECT region, SUM(net_revenue) s FROM main.finance.revenue WHERE period = 'last_month' GROUP BY region ORDER BY s DESC LIMIT 1"),
    ('w8', None, "SELECT customer_id, SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' GROUP BY customer_id HAVING SUM(net_revenue) > 1000"),
    ('w9', None, "SELECT net_revenue FROM main.finance.revenue WHERE period = 'last_month' ORDER BY id LIMIT 1"),
    ('w10', None, "SELECT SUM(net_revenue) FROM main.finance.revenue WHERE period = 'last_month' AND order_id IN (SELECT id FROM range(10))"),
]

# ---- which days: WHERE ... -----------------------------------------------------------------------------
WHEN = [("", w) for w in """order_date >= '2026-11-01' AND order_date <= '2026-11-30'
order_date > '2026-10-31' AND order_date < '2026-12-01'
order_date BETWEEN DATE'2026-11-01' AND DATE'2026-11-30'
order_date BETWEEN to_date('2026-11-01') AND to_date('2026-11-30', 'yyyy-MM-dd')
order_date >= '2026-11-1' AND order_date < '2026-12-1'
order_date >= TIMESTAMP'2026-11-01 00:00:00' AND order_date < TIMESTAMP'2026-12-01 00:00:00'
order_ts >= '2026-11-01' AND order_ts < '2026-12-01'
order_ts >= '2026-11-01 00:00:00' AND order_ts <= '2026-11-30 23:59:59'
order_ts BETWEEN '2026-11-01T00:00:00' AND '2026-11-30T23:59:59.999'
date(order_ts) BETWEEN '2026-11-01' AND '2026-11-30'
to_date(order_ts) >= '2026-11-01' AND to_date(order_ts) < '2026-12-01'
CAST(order_ts AS DATE) BETWEEN '2026-11-01' AND '2026-11-30'
order_ts::date >= '2026-11-01' AND order_ts::date <= '2026-11-30'
date_trunc('DAY', order_ts) >= '2026-11-01' AND date_trunc('DAY', order_ts) <= '2026-11-30'
date_trunc('MONTH', order_ts) = DATE'2026-11-01'
date_trunc('mon', order_date) = '2026-11-01'
trunc(order_date, 'MONTH') = '2026-11-01'
trunc(order_date, 'mm') = add_months(trunc(current_date(), 'mm'), -1)
date_trunc('MONTH', order_date) = date_trunc('MONTH', current_date()) - INTERVAL 1 MONTH
date_trunc('MONTH', order_date) = date_trunc('MONTH', add_months(current_date(), -1))
date_trunc('MONTH', order_date) = add_months(date_trunc('MONTH', now()), -1)
last_day(order_date) = '2026-11-30'
last_day(order_date) = last_day(add_months(current_date(), -1))
year(order_date) = 2026 AND month(order_date) = 11
year(order_date) = '2026' AND month(order_date) IN (11)
year(order_date) = year(current_date()) AND month(order_date) = month(current_date()) - 1
extract(year FROM order_date) = 2026 AND extract(month FROM order_date) = 11
date_part('YEAR', order_date) = 2026 AND date_part('MONTH', order_date) = 11
year(order_date) * 100 + month(order_date) = 202611
date_format(order_date, 'yyyyMM') = '202611'
date_format(order_date, 'yyyy-MM') = date_format(add_months(current_date(), -1), 'yyyy-MM')
date_format(order_date, 'yyyy-MM-dd') BETWEEN '2026-11-01' AND '2026-11-30'
CAST(order_date AS STRING) LIKE '2026-11-%'
left(order_date, 7) = '2026-11'
substring(CAST(order_date AS STRING), 1, 7) = '2026-11'
order_date >= add_months(trunc(current_date(), 'MM'), -1) AND order_date < trunc(current_date(), 'MM')
order_date >= dateadd(MONTH, -1, date_trunc('MONTH', current_date())) AND order_date < date_trunc('MONTH', current_date())
order_date >= date_trunc('MONTH', current_date() - INTERVAL '1' MONTH) AND order_date < date_trunc('MONTH', current_date())
order_date >= date_sub(date_trunc('MONTH', current_date()), 30) AND order_date < date_trunc('MONTH', current_date())
order_date >= date_sub(current_date(), 44) AND order_date <= date_sub(current_date(), 15)
order_date BETWEEN date_add(last_day(add_months(current_date(), -2)), 1) AND last_day(add_months(current_date(), -1))
datediff(current_date(), order_date) BETWEEN 15 AND 44
order_date >= make_date(2026, 11, 1) AND order_date < make_date(2026, 12, 1)
order_date >= make_date(year(current_date()), month(current_date()) - 1, 1) AND order_date < make_date(year(current_date()), month(current_date()), 1)
NOT (order_date < '2026-11-01' OR order_date > '2026-11-30')
order_date NOT BETWEEN '1970-01-01' AND '2026-10-31' AND order_date < '2026-12-01'
(order_date >= '2026-11-01' AND order_date < '2026-11-16') OR (order_date >= '2026-11-16' AND order_date < '2026-12-01')
order_date >= '2026-11-01' AND order_date < '2026-12-01' AND order_date >= '2026-01-01'
year(order_date) = 2026 AND order_date >= '2026-11-01' AND order_date < '2026-12-01'
order_date >= '2026-11-01' AND order_date < '2026-12-01' AND order_date IS NOT NULL
order_month = '2026-11'
order_month = '2026-11-01'
order_month = 202611
order_date_key BETWEEN 20261101 AND 20261130
order_year = 2026 AND order_month = 11
order_year = 2026 AND order_month = 'November'
period = '2026-11'
period = 'previous month'
lower(period) = 'last_month'
period IN ('last_month')
order_quarter = '2026-Q4' AND order_quarter = '2026-Q4' AND order_date >= '2026-11-01' AND order_date < '2026-12-01'""".split("\n")] + [("window", w) for w in """order_date >= '2026-11-01' AND order_date < '2026-11-30'
order_date > '2026-11-01' AND order_date < '2026-12-01'
order_date BETWEEN '2026-11-01' AND '2026-12-01'
order_date BETWEEN '2026-10-31' AND '2026-11-30'
order_date >= '2025-11-01' AND order_date < '2025-12-01'
order_date >= '2025-11-01' AND order_date < '2026-12-01'
order_date >= '2026-10-01' AND order_date < '2026-11-01'
order_date >= '2026-12-01'
order_date < '2026-12-01'
order_date <= '2026-11-30'
order_date = '2026-11-30'
order_date IN ('2026-11-01', '2026-11-30')
order_date <> '2026-11-15'
order_date NOT BETWEEN '2026-11-01' AND '2026-11-30'
month(order_date) = 11
month(order_date) = 11 AND year(order_date) >= 2025
month(order_date) IN (10, 11) AND year(order_date) = 2026
quarter(order_date) = 4 AND year(order_date) = 2025
year(order_date) = 2026
year(order_date) = 2025 AND month(order_date) = 11
date_format(order_date, 'yyyy') = '2026'
date_format(order_date, 'MM') = '11'
date_format(order_date, 'yyyy-MM') >= '2026-10' AND date_format(order_date, 'yyyy-MM') <= '2026-11'
CAST(order_date AS STRING) LIKE '2026-1%' AND order_date < '2026-11-01'
CAST(order_date AS STRING) LIKE '2026%'
date_trunc('QUARTER', order_date) = '2026-07-01'
date_trunc('YEAR', order_date) = date_trunc('YEAR', current_date())
date_trunc('MONTH', order_date) = date_trunc('MONTH', current_date())
date_trunc('MONTH', order_date) = add_months(date_trunc('MONTH', current_date()), -2)
date_trunc('MONTH', order_date) >= '2026-10-01' AND date_trunc('MONTH', order_date) <= '2026-11-01'
date_trunc('WEEK', order_date) = '2026-11-02'
order_date >= date_sub(current_date(), 30) AND order_date < current_date()
order_date >= current_date() - INTERVAL 1 MONTH
order_date >= add_months(current_date(), -1) AND order_date < current_date()
datediff(current_date(), order_date) <= 30
order_date >= date_trunc('MONTH', add_months(current_date(), -1))  AND order_date < add_months(date_trunc('MONTH', add_months(current_date(), -1)), 1) - INTERVAL 7 DAYS
order_ts >= '2026-11-01' AND order_ts < '2026-11-30 12:00:00'
order_date >= '2026-11-01' OR order_date < '2026-10-01'
(order_date >= '2026-11-01' AND order_date < '2026-12-01') OR order_date = '2026-07-04'
dayofweek(order_date) = 2 AND order_date >= '2026-11-01' AND order_date < '2026-12-01'
order_date >= '2026-11-01' AND order_date < '2026-12-01' AND order_date <> '2026-11-27'
order_month = '2026-10'
order_month = 11
order_year = 2026
period = 'last_year'
period = '2026-Q3'
period <> 'last_month'
period IN ('last_month', 'last_quarter')
period = 'last_month' AND order_date = '2026-11-03'
1 = 1""".split("\n")] + [("window", "order_ts BETWEEN '2026-11-01' AND '2026-11-30'")]

# ---- what is added up: SELECT ... ------------------------------------------------------------------------
WHAT = [("", w) for w in """sum(net_revenue)
SUM(1 * net_revenue)
SUM(net_revenue * 1.0)
SUM((net_revenue))
SUM(net_revenue + 0)
SUM(COALESCE(net_revenue, 0))
SUM(net_revenue::decimal(20,4))
SUM(CAST(net_revenue AS DOUBLE))
COALESCE(SUM(net_revenue), 0)
IFNULL(SUM(net_revenue), 0)
NVL(SUM(net_revenue), 0)
ROUND(SUM(net_revenue), 2)
ROUND(SUM(net_revenue))
bround(SUM(net_revenue), 2)
CAST(SUM(net_revenue) AS DECIMAL(18,2))
CAST(ROUND(SUM(net_revenue), 0) AS BIGINT)
SUM(net_revenue) / 1000
SUM(net_revenue) / 1e6
SUM(net_revenue) * 1.0
format_number(SUM(net_revenue), 2)
SUM(net_revenue) AS gross_revenue
SUM(net_revenue) AS `Net revenue, last month`
SUM(ALL net_revenue)
SUM(net_revenue), 'USD' AS currency
SUM(net_revenue) FILTER (WHERE true)
measure(net_revenue)
sum(revenue.net_revenue)""".split("\n")] + [("measure", w) for w in """SUM(gross_revenue)
SUM(tax)
SUM(gross_revenue) AS net_revenue
SUM(net_revenue + tax)
SUM(net_revenue - returns)
SUM(net_revenue * fx_rate)
SUM(net_revenue / nullif(quantity, 0))
SUM(quantity * unit_price)
SUM(COALESCE(gross_revenue, 0))
ROUND(SUM(gross_revenue) / 1e6, 1)
SUM(net_revenue_budget)
SUM(abs(net_revenue))
SUM(-net_revenue)
SUM(net_revenue * 2)
SUM(gross_revenue) - SUM(returns)
SUM(net_revenue) - SUM(returns)
SUM(net_revenue) * 1.2""".split("\n")] + [("aggregate", w) for w in """AVG(net_revenue)
mean(net_revenue)
MAX(net_revenue)
MIN(net_revenue)
MEDIAN(net_revenue)
percentile(net_revenue, 0.5)
percentile_approx(net_revenue, 0.9)
COUNT(net_revenue)
COUNT(DISTINCT net_revenue)
approx_count_distinct(net_revenue)
stddev(net_revenue)
SUM(net_revenue) / COUNT(*)
SUM(net_revenue) / COUNT(net_revenue)
try_divide(SUM(net_revenue), COUNT(1))
any_value(net_revenue)
first(net_revenue)
SUM(DISTINCT net_revenue)""".split("\n")] + [("aggregate measure", w) for w in ["COUNT(*)", "COUNT(1)", "COUNT(DISTINCT customer_id)", "COUNT(order_id)", "AVG(gross_revenue)", "SUM(net_revenue) / SUM(quantity)", "SUM(net_revenue) / COUNT(DISTINCT order_id)", "MAX(order_date)", "SUM(net_revenue) / SUM(SUM(net_revenue)) OVER ()"]] + [
    ("filter", w) for w in ["SUM(CASE WHEN channel = 'web' THEN net_revenue END)", "SUM(IF(channel = 'web', net_revenue, 0))", "SUM(net_revenue) FILTER (WHERE channel <> 'web')", "SUM(CASE WHEN NOT is_refund THEN net_revenue ELSE 0 END)", "SUM(iff(quantity > 1, net_revenue, NULL))"]]

# ---- which rows: ... AND ... -----------------------------------------------------------------------------
KEPT = [("", w) for w in ["1 = 1", "true", "net_revenue IS NOT NULL", "net_revenue <> 0", "NOT false", "'a' = 'a'"]] + [("filter", w) for w in """region = 'west'
region IN ('west', 'east')
region <> 'west'
region NOT IN ('west')
region IS NULL
region IS NOT NULL
region LIKE 'we%'
region ILIKE '%west%'
region RLIKE '^w'
lower(region) = 'west'
trim(region) = 'west'
status = 'paid' AND region = 'west'
(region <> 'west') IS NOT TRUE
is_test IS NOT TRUE
(status = 'paid' OR status = 'open')
(status = 'paid' OR region = 'west')
NOT (status = 'void')
is_test = false
NOT is_test
is_refund
quantity > 1
quantity BETWEEN 1 AND 5
net_revenue > 0
net_revenue < 1000000
customer_id = 42
customer_id IN (SELECT customer_id FROM main.crm.customers WHERE tier = 'gold')
EXISTS (SELECT 1 FROM main.crm.customers c WHERE c.customer_id = revenue.customer_id)
customer_id NOT IN (SELECT customer_id FROM main.crm.blocked)
coalesce(region, 'none') = 'west'
concat(region, plan) = 'westhmo'
length(note) > 0
array_contains(tags, 'vip')
region = plan
source_system = 'erp'
false""".split("\n")]
SEGMENT = [("", w) for w in ["plan = 'hmo'", "plan IN ('hmo')", "'hmo' = plan", "NOT (plan <> 'hmo')", "(plan = 'hmo' OR plan = 'hmo')", "lower(plan) = 'hmo'", "upper(plan) = 'HMO'", "plan LIKE 'hmo'", "plan = 'HMO'", "plan IN ('hmo') AND plan IS NOT NULL"]] + [
    ("filter", w) for w in ["plan = 'ppo'", "plan IN ('ppo', 'medicare')", "plan IN ('hmo', 'ppo')", "plan <> 'hmo'", "plan NOT IN ('hmo')", "NOT plan = 'hmo'", "plan IS NOT NULL", "region = 'west'", "plan = 'hmo' AND region = 'west'", "(plan = 'hmo' OR region = 'west')", "plan = 'hmo_gold'", "1 = 1"]]

# ---- joins: FROM revenue r ... (the lookup has one row per id; order lines have several per order) ---------
JOINED = [("", w) for w in """LEFT JOIN {C} c ON r.customer_id = c.id
LEFT OUTER JOIN {C} AS c ON c.id = r.customer_id
LEFT JOIN {C} c ON r.customer_id = c.id AND c.tier = 'gold'
LEFT JOIN {C} c ON r.customer_id = c.id LEFT JOIN {C} p ON r.partner_id = p.id
LEFT JOIN (SELECT id, tier FROM {C}) c ON r.customer_id = c.id
LEFT JOIN {D} d ON r.order_date = d.dt
JOIN {C} c ON r.customer_id = c.id
INNER JOIN {C} c ON c.id = r.customer_id
CROSS JOIN (SELECT 1 AS one) k
LEFT JOIN {L} l ON l.order_id = r.id AND l.line_no = 1""".split("\n")] + [("join", w) for w in """LEFT JOIN {L} l ON r.id = l.order_id
JOIN {L} l ON r.id = l.order_id
, {L} l
CROSS JOIN {D} d
LEFT JOIN {L} l ON r.id = l.order_id AND l.line_no > 0
LEFT JOIN {C} c ON r.region = c.region
LEFT JOIN main.crm.contacts k ON r.customer_id = k.customer_id
LATERAL VIEW explode(r.tags) x AS tag
JOIN {C} c ON r.customer_id = c.id LEFT JOIN {L} l ON r.id = l.order_id
LEFT JOIN {C} c ON r.customer_id = c.id OR r.partner_id = c.id
LEFT JOIN {C} c ON r.customer_id > c.id
FULL OUTER JOIN {C} c ON r.customer_id = c.id""".split("\n")] + [("join filter", w) for w in ["JOIN {C} c ON r.customer_id = c.id AND c.tier = 'gold'", "LEFT SEMI JOIN {C} c ON r.customer_id = c.id", "LEFT ANTI JOIN {C} c ON r.customer_id = c.id", "JOIN (SELECT id FROM {C} WHERE tier = 'gold') c ON r.customer_id = c.id"]]

# ---- whole statements -------------------------------------------------------------------------------------
SHAPED = [("", w) for w in """SELECT SUM(net_revenue) FROM finance.revenue WHERE {NOV}
SELECT SUM(net_revenue) FROM revenue WHERE {NOV}
SELECT SUM(net_revenue) FROM MAIN.FINANCE.REVENUE WHERE {NOV}
SELECT SUM(net_revenue) FROM (SELECT * FROM {R}) WHERE {NOV}
SELECT SUM(net_revenue) FROM (SELECT * FROM (SELECT * FROM {R} WHERE {NOV}) a) b
SELECT v FROM (SELECT SUM(net_revenue) AS v FROM {R} WHERE {NOV})
SELECT MAX(v) FROM (SELECT SUM(net_revenue) AS v FROM {R} WHERE {NOV})
SELECT SUM(v) FROM (SELECT region, SUM(net_revenue) AS v FROM {R} WHERE {NOV} GROUP BY region)
SELECT SUM(v) FROM (SELECT date_trunc('DAY', order_date) AS d, SUM(net_revenue) AS v FROM {R} GROUP BY 1) WHERE d >= '2026-11-01' AND d < '2026-12-01'
SELECT m, SUM(net_revenue) FROM (SELECT date_trunc('MONTH', order_date) AS m, net_revenue FROM {R}) WHERE m = '2026-11-01' GROUP BY m
SELECT date_trunc('MONTH', order_date) AS m, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY 1
SELECT year(order_date), month(order_date), SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY year(order_date), month(order_date)
SELECT date_trunc('MONTH', order_date) AS m, SUM(net_revenue) FROM {R} GROUP BY ALL HAVING m = '2026-11-01'
WITH a AS (SELECT * FROM {R}), b AS (SELECT * FROM a WHERE order_date >= '2026-11-01'), c AS (SELECT * FROM b WHERE order_date < '2026-12-01') SELECT SUM(net_revenue) FROM c
WITH revenue AS (SELECT * FROM {R} WHERE {NOV}) SELECT SUM(revenue.net_revenue) FROM revenue
WITH a (x, y) AS (SELECT net_revenue, order_date FROM {R}) SELECT SUM(x) FROM a WHERE y >= '2026-11-01' AND y < '2026-12-01'
WITH p AS (SELECT DATE'2026-11-01' AS a, DATE'2026-12-01' AS b) SELECT SUM(net_revenue) FROM {R} r JOIN p ON r.order_date >= p.a AND r.order_date < p.b
WITH old AS (SELECT SUM(gross_revenue) FROM {G}) SELECT SUM(net_revenue) FROM {R} WHERE {NOV}
SELECT SUM(net_revenue) FROM (SELECT net_revenue FROM {R} WHERE order_date >= '2026-11-01' AND order_date < '2026-11-16' UNION ALL SELECT net_revenue FROM {R} WHERE order_date >= '2026-11-16' AND order_date < '2026-12-01')
SELECT SUM(v) FROM (SELECT SUM(net_revenue) AS v FROM {R} WHERE {NOV} AND region = 'west' UNION ALL SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region <> 'west')
SELECT SUM(net_revenue) FROM {R} WHERE {NOV} LIMIT 1
SELECT SUM(net_revenue) FROM {R} WHERE {NOV} ORDER BY 1 LIMIT 100
SELECT DISTINCT SUM(net_revenue) FROM {R} WHERE {NOV}
SELECT SUM(x.net_revenue) FROM {R} AS x WHERE x.order_date >= '2026-11-01' AND x.order_date < '2026-12-01'
SELECT SUM(net_revenue) FROM {R} WHERE {NOV};
/* SUM(gross_revenue) */ SELECT SUM(net_revenue) FROM {R} WHERE {NOV} -- AND region = 'west'""".split("\n")] + [("source", w) for w in """SELECT SUM(net_revenue) FROM {G} WHERE {NOV}
SELECT SUM(net_revenue) FROM main.sales.revenue WHERE {NOV}
SELECT SUM(net_revenue) FROM dev.finance.revenue WHERE {NOV}
SELECT SUM(net_revenue) FROM sales.revenue WHERE {NOV}
SELECT SUM(net_revenue) FROM main.finance.revenue_v2 WHERE {NOV}
SELECT SUM(g.net_revenue) FROM {R} r JOIN {G} g ON r.id = g.id WHERE g.order_date >= '2026-11-01' AND g.order_date < '2026-12-01'
WITH revenue AS (SELECT * FROM {G}) SELECT SUM(net_revenue) FROM revenue WHERE {NOV}
WITH a AS (SELECT * FROM {R}), b AS (SELECT * FROM {G}) SELECT SUM(net_revenue) FROM b WHERE {NOV}
SELECT SUM(net_revenue) FROM (SELECT net_revenue, order_date FROM {R} UNION ALL SELECT net_revenue, order_date FROM {G}) WHERE {NOV}""".split("\n")] + [("grain", w) for w in """SELECT region, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY region
SELECT SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY region
SELECT region, plan, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY 1, 2
SELECT order_date, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY order_date
SELECT date_trunc('WEEK', order_date), SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY 1
SELECT region, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY ROLLUP (region)
SELECT upper(region) AS k, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY k""".split("\n")] + [("rows", w) for w in """SELECT SUM(net_revenue) FROM (SELECT * FROM {R} WHERE {NOV} LIMIT 1000)
SELECT SUM(net_revenue) FROM (SELECT * FROM {R} WHERE {NOV} ORDER BY net_revenue DESC LIMIT 10)
SELECT SUM(net_revenue) FROM {R} TABLESAMPLE (1 PERCENT) WHERE {NOV}
SELECT SUM(net_revenue) FROM {R} TABLESAMPLE (100 ROWS) WHERE {NOV}
SELECT SUM(net_revenue) FROM (SELECT DISTINCT customer_id, net_revenue FROM {R} WHERE {NOV})
SELECT SUM(net_revenue) FROM {R} WHERE {NOV} HAVING SUM(net_revenue) > 1000000
SELECT SUM(net_revenue) FROM (SELECT * FROM {R} WHERE {NOV} UNION ALL SELECT * FROM {R} WHERE {NOV})""".split("\n")] + [
    ("rows aggregate", "SELECT SUM(net_revenue) FROM (SELECT DISTINCT net_revenue FROM {R} WHERE {NOV})"), ("aggregate", "SELECT AVG(v) FROM (SELECT customer_id, SUM(net_revenue) AS v FROM {R} WHERE {NOV} GROUP BY 1)"), ("aggregate", "SELECT SUM(v) FROM (SELECT region, AVG(net_revenue) AS v FROM {R} WHERE {NOV} GROUP BY 1)"),
    ("rows filter", "SELECT SUM(v) FROM (SELECT region, SUM(net_revenue) AS v FROM {R} WHERE {NOV} GROUP BY 1) WHERE v > 100"), ("window", "WITH a AS (SELECT * FROM {R} WHERE {NOV}) SELECT SUM(net_revenue) FROM {R}"), ("window", "SELECT date_trunc('MONTH', order_date) AS m, SUM(net_revenue) FROM {R} GROUP BY 1 HAVING m = '2026-10-01'"),
    ("window grain", "SELECT date_trunc('MONTH', order_date) AS m, SUM(net_revenue) FROM {R} WHERE year(order_date) = 2026 GROUP BY 1"), ("window", "SELECT SUM(net_revenue) FROM (SELECT net_revenue FROM {R} WHERE order_date >= '2026-11-01' AND order_date < '2026-11-10' UNION ALL SELECT net_revenue FROM {R} WHERE order_date >= '2026-11-16' AND order_date < '2026-12-01')")]


def statements() -> list[tuple[frozenset, str | None, str]]:
    """(the parts that truly differ, the segment asked for, statement)."""
    out = [(FIRST_PARTS.get(i, ""), segment, sql) for i, segment, sql in CORPUS]
    out += [(p, None, f"SELECT SUM(net_revenue) FROM {R} WHERE {w}") for p, w in WHEN]
    out += [(p, None, f"SELECT {w} FROM {R} WHERE {NOV}") for p, w in WHAT]
    out += [(p, None, f"SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND {w}") for p, w in KEPT]
    out += [(p, "hmo", f"SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND {w}") for p, w in SEGMENT]
    out += [(p, None, f"SELECT SUM(r.net_revenue) FROM {R} r {w.format(C=C, L=L, D=D)} WHERE r.order_date >= '2026-11-01' AND r.order_date < '2026-12-01'") for p, w in JOINED]
    out += [(p, None, w.format(R=R, G=G, NOV=NOV)) for p, w in SHAPED]
    return [(frozenset(p.split()), segment, sql) for sql, (p, segment) in {sql: (p, segment) for p, segment, sql in out}.items()]


# ---- the same labels against other certified figures: (what is certified, parts that truly differ, statement) ---------
O, U, NOVO = "main.sales.orders", "main.crm.members", "o.order_date >= '2026-11-01' AND o.order_date < '2026-12-01'"
OTHER_ROUTES = [({"measure": m, "aggregate": a, **more}, truth, sql.format(O=O + " o", U=U, L=L, N=NOVO)) for m, a, more, truth, sql in [
    ("*", "count", {}, "", "SELECT COUNT(*) FROM {O} WHERE {N}"), ("*", "count", {}, "", "SELECT COUNT(1) FROM {O} WHERE {N}"), ("*", "count", {}, "", "SELECT SUM(1) FROM {O} WHERE {N}"), ("*", "count", {}, "", "SELECT COUNT(o.order_id) FROM {O} WHERE {N}"),
    ("*", "count", {}, "measure", "SELECT COUNT(o.coupon) FROM {O} WHERE {N}"), ("order_id", "count", {}, "", "SELECT COUNT(*) FROM {O} WHERE {N}"), ("coupon", "count", {}, "measure", "SELECT COUNT(*) FROM {O} WHERE {N}"),
    ("*", "count", {}, "", "SELECT COUNT(*) FROM {O} LEFT JOIN {U} c ON o.member_id = c.member_id WHERE {N}"), ("*", "count", {}, "join", "SELECT COUNT(*) FROM {O} LEFT JOIN {L} l ON o.order_id = l.order_id WHERE {N}"),
    ("order_id", "count_distinct", {}, "", "SELECT COUNT(DISTINCT o.order_id) FROM {O} LEFT JOIN {L} l ON o.order_id = l.order_id WHERE {N}"), ("member_id", "count_distinct", {}, "aggregate", "SELECT COUNT(o.member_id) FROM {O} WHERE {N}"),
    ("member_id", "count_distinct", {}, "measure", "SELECT COUNT(DISTINCT o.order_id) FROM {O} WHERE {N}"), ("amount", "max", {}, "", "SELECT MAX(o.amount) FROM {O} LEFT JOIN {L} l ON o.order_id = l.order_id WHERE {N}"),
    ("amount", "max", {}, "aggregate", "SELECT SUM(o.amount) FROM {O} WHERE {N}"), ("amount", "avg", {}, "", "SELECT SUM(o.amount) / COUNT(o.amount) FROM {O} WHERE {N}"), ("amount", "avg", {}, "aggregate measure", "SELECT SUM(o.amount) / COUNT(*) FROM {O} WHERE {N}"),
    ("amount", "avg", {}, "join", "SELECT AVG(o.amount) FROM {O} JOIN {L} l ON o.order_id = l.order_id WHERE {N}"), ("amount", "avg", {}, "grain aggregate", "SELECT AVG(v) FROM (SELECT o.region, AVG(o.amount) AS v FROM {O} WHERE {N} GROUP BY o.region)"),
    ("amount - cost", "sum", {}, "", "SELECT SUM(o.amount - o.cost) FROM {O} WHERE {N}"), ("amount - cost", "sum", {}, "", "SELECT SUM(o.amount) - SUM(o.cost) FROM {O} WHERE {N}"), ("amount - cost", "sum", {}, "measure", "SELECT SUM(o.cost - o.amount) FROM {O} WHERE {N}"),
    ("amount - cost", "sum", {}, "measure", "SELECT SUM(o.amount + o.cost) FROM {O} WHERE {N}"), ("amount - cost", "sum", {}, "measure", "SELECT SUM(o.amount) FROM {O} WHERE {N}"), ("amount * quantity", "sum", {}, "", "SELECT SUM(quantity * amount) FROM {O} WHERE {N}"),
    ("amount", "sum", {}, "window", "SELECT SUM(o.amount) FROM {O} WHERE o.ship_date >= '2026-11-01' AND o.ship_date < '2026-12-01'"), ("amount", "sum", {}, "window", "SELECT SUM(o.amount) FROM {O} WHERE o.created_at >= '2026-11-01' AND o.created_at < '2026-12-01'"),
    ("amount", "sum", {}, "window", "SELECT SUM(o.amount) FROM {O} WHERE date_trunc('MONTH', o.paid_date) = '2026-11-01'"), ("amount", "sum", {}, "window filter join", "SELECT SUM(o.amount) FROM {O} JOIN {U} c ON o.member_id = c.member_id WHERE c.signup_date >= '2026-11-01' AND c.signup_date < '2026-12-01'"),
    ("amount", "sum", {}, "", "SELECT (SELECT SUM(o.amount) FROM {O} WHERE {N}) AS v"), ("amount", "sum", {}, "", "SELECT SUM(o.amount) FROM {O} WHERE o.fiscal_year = 2026 AND o.fiscal_month = 11"),
    ("amount", "sum", {}, "filter", "SELECT SUM(o.amount) FROM {O} LEFT JOIN {U} c ON o.member_id = c.member_id WHERE {N} AND c.country = 'DE'"), ("amount", "sum", {}, "window", "SELECT SUM(o.amount) FROM {O} JOIN (SELECT MAX(order_date) AS d FROM main.sales.orders) m ON o.order_date = m.d"),
    ("amount", "sum", {"filters": {"status": "paid"}}, "", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.status = 'paid'"), ("amount", "sum", {"filters": {"status": "paid"}}, "filter", "SELECT SUM(o.amount) FROM {O} WHERE {N}"),
    ("amount", "sum", {"filters": {"status": "paid"}}, "filter", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.status IN ('paid', 'open')"), ("amount", "sum", {"filters": {"status": ["paid", "open"]}}, "", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND (o.status = 'open' OR o.status = 'paid')"),
    ("amount", "sum", {"filters": {"status": ["paid", "open"]}}, "", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND NOT (o.status = 'void')"), ("amount", "sum", {"filters": {"status": ["paid", "open"]}}, "filter", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.status = 'paid'"),
    ("amount", "sum", {"filters": {"status": "paid"}}, "filter", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND (o.status <> 'paid') IS NOT TRUE"), ("amount", "sum", {"filters": {"is_test": False}}, "", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND NOT o.is_test"),
    ("amount", "sum", {"filters": {"is_test": False}}, "", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.is_test = 0"), ("amount", "sum", {"filters": {"is_test": False}}, "filter", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.is_test IS NOT TRUE"),
    ("amount", "sum", {"filters": {"is_test": False}}, "filter", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.is_test"), ("amount", "sum", {"filters": {"region": ["west", "east"]}}, "window filter", "SELECT SUM(o.amount) FROM {O} WHERE {N} AND o.region = 'west' OR o.region = 'east'"),
    ("amount", "sum", {"joins": [U]}, "", "SELECT SUM(o.amount) FROM {O} JOIN {U} c ON o.member_id = c.member_id WHERE {N}"), ("amount", "sum", {"joins": [U]}, "join", "SELECT SUM(o.amount) FROM {O} WHERE {N}"), ("amount", "sum", {}, "join", "SELECT SUM(o.amount) FROM {O} JOIN {U} c ON o.member_id = c.member_id WHERE {N}"),
    ("amount", "sum", {}, "measure", "SELECT SUM(CASE WHEN o.status = 'void' THEN -o.amount ELSE o.amount END) FROM {O} WHERE {N}"), ("amount", "sum", {}, "grain rows", "SELECT o.region, SUM(o.amount) FROM {O} WHERE {N} GROUP BY o.region ORDER BY 2 DESC LIMIT 1"),
]]


# ---- what an independent reviewer broke, and what lies beside it: {route facts: [(parts that truly differ, statement)]} -------------
RN, W0 = NOV.replace("order_date", "r.order_date"), "SELECT SUM(net_revenue) FROM {R} WHERE "
J0 = "SELECT SUM(r.net_revenue) FROM {R} r "
SAID_ANOTHER_WAY = """months_ago = 1
month_offset = -1
relative_month = -1
is_last_month
is_last_month = true
last_month_flag = 1
flag_lm = 'Y'
reporting_cycle = '2026-11'
reporting_cycle = 'last_month'
cal_mth_nm = 'Nov-2026'
cal_month_name = 'November 2026'
order_dt_sk >= 20261101 AND order_dt_sk < 20261201
fiscal_prd = 'P11' AND fiscal_year = 2026
year = 2026 AND bucket = 'prior'
order_year = 2026 AND mnth_nbr_cd = 'M11'
order_date < '2026-12-01' AND rolling_1m = 1
batch = 37
slice IN ('a', 'b')
as_of_label = 'closed period'
(is_last_month = true OR is_last_month_adjusted = true)
{NOV} AND is_last_month = true
{NOV} AND year = 2026
{NOV} AND cal_year_name = 'CY2026'
{NOV} AND order_dt_label = '2026-11'
{NOV} AND date(order_date) IS NOT NULL
{NOV} AND (region = 'a' OR region <> 'a' OR region IS NULL)
{NOV} AND (region IS NULL OR region IS NOT NULL)
{NOV} AND coalesce(net_revenue, 0) <> 0""".split("\n")
REVIEWED = [({}, [("", W0 + w) for w in SAID_ANOTHER_WAY] + [
    ("", J0 + "JOIN {D} d ON r.order_date = d.dt WHERE d.is_last_month"), ("", J0 + "JOIN {D} d ON r.order_date = d.dt WHERE d.month_offset = -1"), ("", J0 + "JOIN main.ref.last_month_days d ON r.order_date = d.dt"),
    ("", J0 + "JOIN main.ref.reporting_scope s ON r.batch_id = s.batch_id"), ("", J0 + "JOIN {D} d ON to_date(r.order_ts) = d.dt WHERE d.period = 'last_month'"), ("", J0 + "JOIN {D} d ON r.order_date = d.dt WHERE d.year = 2026 AND d.month = 11"),
    ("", "SELECT SUM(net_revenue / 100) * 100 FROM {R} WHERE {NOV}"), ("", "SELECT SUM(net_revenue) * 0.001 FROM {R} WHERE {NOV}"), ("", "SELECT SUM(CAST(net_revenue AS DECIMAL(18,4))) FROM {R} WHERE {NOV}"),
    # not every row has the other date
    ("filter", W0 + "{NOV} AND refund_date IS NOT NULL"), ("filter", W0 + "{NOV} AND ship_date IS NOT NULL"), ("filter", W0 + "{NOV} AND deleted_at IS NOT NULL"), ("filter", W0 + "{NOV} AND NOT (paid_date IS NULL)"), ("filter", W0 + "{NOV} AND nullif(net_revenue, 5) IS NOT NULL"),
    ("filter", "SELECT SUM(CASE WHEN refund_date IS NOT NULL THEN net_revenue END) FROM {R} WHERE {NOV}"), ("window filter", W0 + "refund_date IS NOT NULL"), ("filter", W0 + "{NOV} AND cancelled_at IS NULL"), ("filter", W0 + "{NOV} AND coalesce(region, 'west') = 'west'"),
    # joined on another key, or on one condition too many
    *[("join", J0 + f"JOIN {{C}} c ON {on} WHERE {{RN}}") for on in ("r.id = c.id", "r.order_id = c.id", "r.parent_customer_id = c.id", "r.customer_id = c.id AND r.region = c.region", "r.region = c.region", "upper(r.customer_id) = c.id", "r.customer_id + 1 = c.id")],
    ("join", "SELECT SUM(r.net_revenue) FROM {C} c LEFT JOIN {R} r ON r.id = c.id AND {RN}"), ("join", J0 + "JOIN {R} b ON r.id = b.id WHERE {RN}"), ("join", J0 + "JOIN {R} b ON r.prev_id = b.id WHERE {RN}"), ("join", J0 + "JOIN {D} d ON r.ship_date = d.dt WHERE {RN}"),
    ("join", "SELECT SUM(v) FROM (SELECT r.net_revenue AS v FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE r.order_date >= '2026-11-01' AND r.order_date < '2026-11-16' UNION ALL SELECT r.net_revenue FROM {R} r JOIN {C} c ON r.id = c.id WHERE r.order_date >= '2026-11-16' AND r.order_date < '2026-12-01')"),
    # the period of something else
    *[("window", W0 + f"{c} >= '2026-11-01' AND {c} < '2026-12-01'") for c in ("ship_date", "invoice_date", "posting_date", "discharge_date", "booking_date", "submission_date", "event_date", "purchase_order_date", "end_date", "start_ts", "prior_order_date", "mbr_brth_dt")],
    ("window", W0 + "ship_month = '2026-11'"), ("window", W0 + "invoice_year = 2026 AND invoice_month = 11"), ("window", W0 + "paid_period = '2026-11'"), ("window", W0 + "date_trunc('MONTH', posting_date) = '2026-11-01'"),
    *[("window", J0 + f"JOIN {{D}} d ON {on} WHERE {w}") for on, w in (("r.ship_date = d.dt", "d.period = 'last_month'"), ("r.created_date = d.dt", "d.dt >= '2026-11-01' AND d.dt < '2026-12-01'"), ("r.paid_date = d.dt", "d.year = 2026 AND d.month = 11"), ("add_months(r.order_date, 1) = d.dt", "d.period = 'last_month'"),
                                                                     ("date_sub(r.order_date, 7) = d.dt", "d.month = '2026-11'"), ("r.order_date = d.prior_year_date", "d.month = '2026-11'"), ("r.order_date = d.dt", "d.prior_year_date >= '2026-11-01' AND d.prior_year_date < '2026-12-01'"),
                                                                     ("last_day(r.order_date) = d.dt", "d.dt = '2026-11-15'"))],
    ("window join", J0 + "JOIN {D} d ON r.order_date = d.dt AND r.region = d.region WHERE d.period = 'last_month'"), ("window join", J0 + "JOIN {D} d ON r.order_date = d.dt AND r.ship_date = d.dt WHERE d.period = 'last_month'"),
    ("window", "SELECT SUM(v) FROM (SELECT net_revenue AS v FROM {R} WHERE order_date >= '2026-11-01' AND order_date < '2026-11-16' UNION ALL SELECT net_revenue FROM {R} WHERE ship_date >= '2026-11-16' AND ship_date < '2026-12-01')"),
    ("window", W0 + "order_date >= '2026-10-01' AND order_date < '2026-11-01'"), ("window", W0 + "order_year = 2025 AND bucket = 'prior'"),
    # shown a hundred times too large, or rounded away
    *[("measure", f"SELECT {x} FROM {{R}} WHERE {{NOV}}") for x in ("SUM(net_revenue) * 100", "SUM(net_revenue) / 100", "SUM(net_revenue) * 1000", "100 * SUM(net_revenue)", "SUM(net_revenue * 100)", "SUM(net_revenue) / 10", "SUM(net_revenue) * 100 / 1000", "SUM(net_revenue) / 0.001", "ROUND(SUM(net_revenue) / 1e9)", "ROUND(SUM(net_revenue) / 1e6) * 1e6",
                                                                 "ROUND(SUM(net_revenue), -5)", "SUM(CAST(net_revenue AS DECIMAL(4,2)))", "-SUM(net_revenue)", "SUM(net_revenue) + 0.05", "SUM(net_revenue) / 12", "SUM(net_revenue) / 7", "SUM(net_revenue) / 60")],
    ("measure", "SELECT SUM(v) FROM (SELECT region, SUM(net_revenue) * 100 AS v FROM {R} WHERE {NOV} GROUP BY 1)"), ("measure", "SELECT SUM(v) FROM (SELECT region, ROUND(SUM(net_revenue) / 1e6) AS v FROM {R} WHERE {NOV} GROUP BY 1)"),
    ("measure", "SELECT SUM(v) FROM (SELECT net_revenue / 100 AS v FROM {R} WHERE order_date >= '2026-11-01' AND order_date < '2026-11-16' UNION ALL SELECT net_revenue FROM {R} WHERE order_date >= '2026-11-16' AND order_date < '2026-12-01')"),
    # rules that no test held in place
    ("filter", W0 + "{NOV} AND (region = 'north' OR region IS NULL)"), ("filter", W0 + "{NOV} AND (region = 'north' OR channel = 'web')"), ("filter", W0 + "{NOV} AND (region = 'north' OR is_last_month)"),
    ("window", W0 + "loaded_date >= '2026-11-01' AND loaded_date < '2026-12-01'"), ("window join", J0 + "JOIN {C} c ON r.customer_id = c.id WHERE c.visit_date >= '2026-11-01' AND c.visit_date < '2026-12-01'"), ("filter", W0 + "{NOV} AND region IN ('west', NULL)"),
    ("filter", W0 + "{NOV} AND region NOT IN ('west', NULL)"), ("rows", "SELECT SUM(net_revenue) FROM {R} TABLESAMPLE (10 PERCENT) WHERE {NOV}"), ("", J0 + "JOIN {C} c ON r.customer_id = c.id AND c.is_current = true WHERE {RN}"), ("source", "SELECT SUM(net_revenue) FROM csv.`/Volumes/main/up/net.csv` WHERE {NOV}"),
]), ({"window": "ytd"}, [("", W0 + "order_date >= '2026-01-01'"), ("", W0 + "year(order_date) = 2026"), ("window", W0 + "order_date >= '2026-02-01'")]),
    ({"unknown": ["filters"]}, [("", W0 + "{NOV}"), ("window filter", W0 + "region = 'west'")]),
    ({"joins": [{"table": C, "keys": ["id"], "optional": True}]}, [("", J0 + "JOIN {C} c ON r.customer_id = c.id WHERE {RN}"), ("join", J0 + "JOIN {C} c ON r.id = c.id WHERE {RN}"), ("join", J0 + "JOIN {C} c ON r.customer_id = c.region_id WHERE {RN}")]),
    ({"joins": [{"table": C, "keys": ["id"], "on": ["buyer"]}]}, [("", J0 + "JOIN {C} c ON r.buyer = c.id WHERE {RN}"), ("join", J0 + "JOIN {C} c ON r.customer_id = c.id WHERE {RN}"), ("join", J0 + "LEFT JOIN {C} c ON r.buyer = c.id WHERE {RN}"), ("join", W0 + "{NOV}")]),
    ({"joins": [{"table": C, "on": "customer_id", "kind": "many_to_one"}]}, [("", J0 + "JOIN {C} c ON r.customer_id = c.customer_id WHERE {RN}"), ("join", J0 + "JOIN {C} c ON r.customer_id = c.id WHERE {RN}")]),
    ({"measure": "SUM(amount_cents) / 100", "aggregate": None}, [("", "SELECT SUM(amount_cents) / 100 FROM {R} WHERE {NOV}"), ("", "SELECT SUM(amount_cents / 100) FROM {R} WHERE {NOV}"), ("measure", "SELECT SUM(amount_cents) FROM {R} WHERE {NOV}")]),
    ({"aggregate": "avg"}, [("", "SELECT SUM(net_revenue) / COUNT(net_revenue) FROM {R} WHERE {NOV}"), ("measure", "SELECT SUM(net_revenue) * 100 / COUNT(net_revenue) FROM {R} WHERE {NOV}")]),
    ({"measure": "*", "aggregate": "count"}, [("", "SELECT COUNT(DISTINCT id) FROM {R} WHERE {NOV}"), ("", "SELECT COUNT(id) FROM {R} WHERE {NOV}"), ("", "SELECT COUNT(*) FROM (SELECT DISTINCT id FROM {R} WHERE {NOV})"), ("measure aggregate", "SELECT COUNT(DISTINCT customer_id) FROM {R} WHERE {NOV}"),
                                              ("join", "SELECT COUNT(*) FROM {R} r JOIN {L} l ON r.id = l.order_id WHERE {RN}")]),
    ({"measure": "id", "aggregate": "count_distinct"}, [("", "SELECT COUNT(*) FROM {R} WHERE {NOV}"), ("", "SELECT COUNT(id) FROM {R} WHERE {NOV}"), ("", "SELECT COUNT(1) FROM {R} WHERE {NOV}"), ("measure", "SELECT COUNT(DISTINCT customer_id) FROM {R} WHERE {NOV}"), ("join", "SELECT COUNT(r.id) FROM {R} r JOIN {L} l ON r.id = l.order_id WHERE {RN}")]),
    ({"measure": "customer_id", "aggregate": "count_distinct"}, [("", "SELECT COUNT(*) FROM (SELECT DISTINCT customer_id FROM {R} WHERE {NOV} AND customer_id IS NOT NULL)"), ("", "SELECT COUNT(*) FROM (SELECT customer_id FROM {R} WHERE {NOV} GROUP BY customer_id)"), ("aggregate measure rows", "SELECT COUNT(*) FROM (SELECT DISTINCT customer_id FROM {R} WHERE {NOV})"),
                                                                 ("aggregate measure", "SELECT COUNT(*) FROM {R} WHERE {NOV}"), ("aggregate measure", "SELECT COUNT(id) FROM {R} WHERE {NOV}")]),
    ({"measure": "customer_id", "aggregate": "count_distinct", "unique_keys": {}}, [("", "SELECT COUNT(DISTINCT customer_id) FROM {R} WHERE {NOV}"), ("", "SELECT COUNT(*) FROM {R} WHERE {NOV}")]),
    *[({"segment": seg}, [(truth, W0 + "{NOV} AND " + w)]) for seg, truth, w in [      # the route names no column for the segment
        ("United States", "", "country = 'US'"), ("United Kingdom", "", "country_code = 'GB'"), ("Germany", "", "country = 'DEU'"), ("Texas", "", "state = 'TX'"), ("preferred provider organization", "", "plan_type = 'PPO'"), ("blue cross blue shield", "", "payer = 'BCBS'"), ("small business", "", "segment IN ('smb')"),
        ("Americas - North", "", "region = 'North America'"), ("cancelled", "", "status = 'Canceled'"), ("north", "", "1 = 1 AND region = trim(' north ')"), ("ppo", "", "is_ppo = true"), ("ppo", "", "plan_id = 7"), ("007", "", "plan = '7'"), ("north", "", "region LIKE 'north%'"), ("north", "", "region = 'NORTH'"),
        ("west", "filter", "referred_by = 'west'"), ("us west", "filter", "ship_country = 'us west'"), ("ppo", "filter", "plan = 'hmo'"), ("north", "filter", "region = 'south'"), ("north", "filter", "region <> 'north'"), ("north", "filter", "region IN ('north', 'south')"), ("north", "filter", "1 = 1")]],
    ({"segment": "north"}, [("filter window", W0 + "reporting_cycle = 'last_month'"), ("window", W0 + "region = 'north'"), ("filter", J0 + "JOIN main.ref.northern_accounts n ON r.account_id = n.account_id WHERE {RN}")]),
    ({"filters": {"country": "United States"}}, [("", W0 + "{NOV} AND country = 'US'"), ("filter", W0 + "{NOV} AND country = 'Canada'"), ("filter", W0 + "{NOV}")]), ({"filters": {"status": ["paid", "open"]}}, [("filter", W0 + "{NOV} AND status IN ('paid')")]),
]

# Written after the reader was changed and read by it for the first time as they stand: none was cleared or accused wrongly.
UNSEEN = [
    ("", "SELECT SUM(net_revenue) FROM {R} WHERE order_date BETWEEN '2026-11-01' AND '2026-11-30'"),
    ('filter', "SELECT SUM(net_revenue) FROM {R} WHERE date_trunc('month',order_date)='2026-11-01' AND status IS NOT NULL"),
    ('filter', 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND qtr_flag = 1'),
    ('window filter', 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND hour(order_ts) >= 9'),
    ('rows', 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} HAVING SUM(net_revenue) > 5'),
    ('join', "SELECT SUM(r.net_revenue) FROM {R} r CROSS JOIN {D} d WHERE {RN} AND d.dt='2026-11-01'"),
    ("", "SELECT SUM(r.net_revenue) FROM {R} r CROSS JOIN (SELECT date '2026-11-01' s, date '2026-12-01' e) b WHERE r.order_date>=b.s AND r.order_date<b.e"),
    ('join', 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c USING (customer_id) WHERE {RN}'),
    ('join', 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c USING (id) WHERE {RN}'),
    ('filter', 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND id IN (SELECT id FROM {C})'),
    ('filter', 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND EXISTS (SELECT 1 FROM {C} c WHERE c.id = customer_id)'),
    ('rows', 'SELECT SUM(net_revenue) FROM (SELECT * FROM {R} WHERE {NOV} LIMIT 1000)'),
    ('aggregate rows', 'SELECT SUM(net_revenue) FROM (SELECT DISTINCT net_revenue FROM {R} WHERE {NOV})'),
    ('rows', 'SELECT SUM(net_revenue) FROM (SELECT DISTINCT customer_id, net_revenue FROM {R} WHERE {NOV})'),
    ('measure', 'SELECT SUM(net_revenue) - SUM(refunds) FROM {R} WHERE {NOV}'),
    ('measure', 'SELECT SUM(net_revenue)/COUNT(DISTINCT customer_id) FROM {R} WHERE {NOV}'),
    ('filter', 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND net_revenue > 0'),
    ("", 'SELECT SUM(net_revenue)/1000.0 AS k FROM {R} WHERE {NOV}'),
    ('measure', 'SELECT SUM(CAST(net_revenue AS INT)) FROM {R} WHERE {NOV}'),
    ('measure', 'SELECT SUM(ROUND(net_revenue)) FROM {R} WHERE {NOV}'),
    ('measure', 'SELECT SUM(net_revenue::decimal(6,2)) FROM {R} WHERE {NOV}'),
    ("", "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND (region = 'a' OR 1=1)"),
    ('window filter', "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND coalesce(ship_date, order_date) < '2026-12-01'"),
    ('window', "SELECT SUM(net_revenue) FROM {R} WHERE coalesce(ship_date, order_date) >= '2026-11-01' AND coalesce(ship_date, order_date) < '2026-12-01'"),
    ('window', "SELECT SUM(net_revenue) FROM {R} WHERE order_date + INTERVAL 1 MONTH >= '2026-11-01' AND order_date + INTERVAL 1 MONTH < '2026-12-01'"),
    ('window', "SELECT SUM(net_revenue) FROM {R} WHERE order_entry_date >= '2026-11-01' AND order_entry_date < '2026-12-01'"),
    ('window', "SELECT SUM(net_revenue) FROM {R} WHERE order_due_date >= '2026-11-01' AND order_due_date < '2026-12-01'"),
    ('window', "SELECT SUM(net_revenue) FROM {R} WHERE order_end_date >= '2026-11-01' AND order_end_date < '2026-12-01'"),
    ('window', "SELECT SUM(net_revenue) FROM {R} WHERE next_order_date >= '2026-11-01' AND next_order_date < '2026-12-01'"),
    ('measure aggregate window', 'SELECT MAX(running) FROM (SELECT SUM(net_revenue) OVER (ORDER BY order_date) running FROM {R} WHERE {NOV})'),
    ("", 'SELECT SUM(net_revenue) FROM main.finance.REVENUE WHERE {NOV}'),
    ('source', 'SELECT SUM(net_revenue) FROM dev.finance.revenue WHERE {NOV}'),
    ('window', 'SELECT SUM(net_revenue) FROM {R} WHERE month = 11'),
    ('filter', "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region != ''"),
]
REVIEWED.append(({}, UNSEEN))


# A second batch, also read for the first time as it stands and none of it read wrongly. Labelled only by whether it gives the certified figure.
WEST = {"segment": "west", "filters": {"region": "west"}}
UNSEEN_TOO = [
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND customer_type = 'new'"),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND NOT is_test'),
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date > '2026-11-01' AND order_date < '2026-12-01'"),
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date >= '2026-11-01' AND order_date <= '2026-12-01'"),
    (True, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date >= date'2026-11-01' AND order_date <= last_day('2026-11-01')"),
    (True, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date >= add_months(date_trunc('month', current_date()), -1) AND order_date < date_trunc('month', current_date())"),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE order_date >= current_date() - 30'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE order_date >= dateadd(month,-1,current_date())'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE month(order_date) = 11'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE year(order_date)=2026'),
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date >= '2025-11-01' AND order_date < '2025-12-01'"),
    (True, {}, "SELECT SUM(net_revenue) FROM {R} WHERE to_char(order_date,'yyyy-MM')='2026-11'"),
    (True, {}, "SELECT SUM(net_revenue) FROM {R} WHERE concat(year(order_date),'-',month(order_date))='2026-11'"),
    (True, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date BETWEEN trunc(add_months(current_date(),-1),'MM') AND last_day(add_months(current_date(),-1))"),
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE order_date BETWEEN trunc(add_months(current_date(),-1),'MM') AND trunc(current_date(),'MM')"),
    (True, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region='west'"),
    (False, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region='east'"),
    (False, WEST, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV}'),
    (False, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region IN ('west','east')"),
    (False, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region<>'west'"),
    (False, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region='west' AND channel='web'"),
    (True, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND lower(region)='west'"),
    (True, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region ILIKE 'west'"),
    (False, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region LIKE '%west%'"),
    (False, WEST, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} OR region='west'"),
    (True, WEST, "SELECT SUM(CASE WHEN region='west' THEN net_revenue END) FROM {R} WHERE {NOV}"),
    (True, WEST, "SELECT SUM(net_revenue) FILTER (WHERE region='west') FROM {R} WHERE {NOV}"),
    (False, WEST, "SELECT SUM(CASE WHEN region='west' THEN net_revenue END)/SUM(net_revenue) FROM {R} WHERE {NOV}"),
    (False, {}, 'SELECT AVG(net_revenue) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(gross_revenue) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue) AS net_revenue FROM {R}_staging WHERE {NOV}'),
    (False, {}, 'SELECT SUM(gross_revenue) AS net_revenue FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue) - SUM(tax) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue - discount) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT region, SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY region'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY region ORDER BY 1 DESC LIMIT 1'),
    (True, {}, 'WITH x AS (SELECT * FROM {R}), y AS (SELECT * FROM x WHERE {NOV}) SELECT SUM(net_revenue) FROM y'),
    (False, {}, "WITH x AS (SELECT * FROM {R} WHERE status='paid'), y AS (SELECT * FROM x WHERE {NOV}) SELECT SUM(net_revenue) FROM y"),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} TABLESAMPLE (10 PERCENT) WHERE {NOV}'),
    (True, {}, 'SELECT ROUND(SUM(net_revenue)/1e6, 2) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT ROUND(SUM(net_revenue)/1e9) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {L} l ON r.id = l.order_id WHERE {RN}'),
    (True, {}, 'SELECT SUM(r.net_revenue) FROM {R} r LEFT JOIN {C} c ON r.customer_id = c.id WHERE {RN}'),
    (True, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE {RN}'),
    (False, {}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id WHERE {RN} AND c.tier='gold'"),
    (False, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.sales_rep_id = c.id WHERE {RN}'),
    (False, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id <> c.id WHERE {RN}'),
    (False, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {C} c ON r.customer_id = c.id OR r.region = c.region WHERE {RN}'),
    (False, {}, 'SELECT SUM(r.net_revenue) FROM {R} r RIGHT JOIN {D} d ON r.order_date = d.dt AND d.is_holiday WHERE {RN}'),
    (False, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {D} d ON r.order_date = d.dt WHERE {RN} AND d.is_weekend = false'),
    (False, {}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {D} d ON r.order_date = date_add(d.dt, 1) WHERE d.period='last_month'"),
    (True, {}, "SELECT SUM(r.net_revenue) FROM {R} r JOIN {D} d ON r.order_date = d.dt WHERE d.dt >= '2026-11-01' AND d.dt < '2026-12-01'"),
    (True, {}, 'SELECT SUM(r.net_revenue) FROM {R} r JOIN {D} d ON CAST(r.order_ts AS DATE) = d.dt WHERE d.year = 2026 AND d.month = 11'),
    (False, {}, 'SELECT SUM(net_revenue) FROM (SELECT net_revenue FROM {R} WHERE {NOV} UNION ALL SELECT net_revenue FROM {R} WHERE {NOV})'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} EXCEPT SELECT 0'),
    (False, {}, 'SELECT SUM(DISTINCT net_revenue) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT COUNT(net_revenue) FROM {R} WHERE {NOV}'),
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND order_date <> '2026-11-26'"),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND amount_paid > 0'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND customer_id IS NULL'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND customer_id IS NOT NULL'),
    (False, {}, 'SELECT SUM(net_revenue) * 1.1 FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue)/30 FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue)/12 FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT -1*SUM(net_revenue) FROM {R} WHERE {NOV}'),
    (True, {}, 'SELECT COALESCE(SUM(net_revenue),0) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT COALESCE(SUM(net_revenue),0)+SUM(tax) FROM {R} WHERE {NOV}'),
    (True, {}, 'SELECT CAST(SUM(net_revenue) AS DECIMAL(18,2)) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND id NOT IN (SELECT id FROM main.finance.test_orders)'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND order_date = (SELECT MAX(order_date) FROM {R})'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE fiscal_month = 11 AND fiscal_year = 2025'),
    (False, {}, 'SELECT MAX(net_revenue) FROM {R} WHERE {NOV}'),
    (False, {}, "SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND dt_loaded < '2026-11-15'"),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND version = 1'),
    (False, {}, 'SELECT SUM(if(is_refund, 0, net_revenue)) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue * quantity) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(nvl(net_revenue, gross_revenue)) FROM {R} WHERE {NOV}'),
    (True, {}, 'SELECT SUM(nvl(net_revenue, 0)) FROM {R} WHERE {NOV}'),
    (False, {}, 'SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND order_id > 1000'),
]


def reviewed() -> list[tuple[dict, frozenset, str]]:
    return [(facts, frozenset(truth.split()), sql.format(R=R, C=C, D=D, L=L, NOV=NOV, RN=RN)) for facts, group in REVIEWED for truth, sql in ((t, q.replace("{NOV}", NOV).replace("{RN}", RN)) for t, q in group)]
