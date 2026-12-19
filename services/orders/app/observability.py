"""Windowed service indicators calculated from durable order milestones."""
from datetime import timedelta
import psycopg
from psycopg.rows import dict_row

WINDOW = timedelta(hours=24)
BOOKING_DEADLINE = timedelta(seconds=120)
PAYMENT_DEADLINE = timedelta(seconds=30)
BOOKING_TARGET = 0.99
PAYMENT_TARGET = 0.995


def indicators(database_url, as_of=None):
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        if as_of is None:
            as_of = conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
        # Index-friendly cohort selection. Confirmation and payment outcomes are
        # joined by order ID, including outcomes after the cohort window begins.
        row = conn.execute("""
            WITH booking AS (
                SELECT order_id, occurred_at AS started FROM order_events
                WHERE event_type='OrderCreated' AND occurred_at >= %(start)s AND occurred_at <= %(booking_end)s
            ), payment AS (
                SELECT order_id, occurred_at AS started FROM order_events
                WHERE event_type='PaymentStarted' AND occurred_at >= %(start)s AND occurred_at <= %(payment_end)s
            )
            SELECT
              (SELECT count(*) FROM booking) AS booking_total,
              (SELECT count(*) FROM booking b WHERE EXISTS (
                SELECT 1 FROM order_events e WHERE e.order_id=b.order_id AND e.event_type='OrderConfirmed'
                  AND e.occurred_at >= b.started AND e.occurred_at <= b.started + interval '120 seconds')) AS booking_good,
              (SELECT count(*) FROM payment) AS payment_total,
              (SELECT count(*) FROM payment p WHERE EXISTS (
                SELECT 1 FROM order_events e WHERE e.order_id=p.order_id AND e.event_type IN ('PaymentSucceeded','PaymentDeclined')
                  AND e.occurred_at >= p.started AND e.occurred_at <= p.started + interval '30 seconds')) AS payment_good,
              (SELECT count(*) FROM booking_sagas WHERE stage NOT IN ('COMPLETED','CANCELLED')
                  AND last_error IS NOT NULL AND attempts >= 5) AS sagas_needing_review
        """, {"start":as_of-WINDOW,"booking_end":as_of-BOOKING_DEADLINE,"payment_end":as_of-PAYMENT_DEADLINE}).fetchone()
    def result(good, total, target, deadline):
        return {"good":good, "total":total, "ratio":good/total if total else None,
                "target":target, "deadline_seconds":int(deadline.total_seconds())}
    return {"as_of":as_of.isoformat(),"window_seconds":int(WINDOW.total_seconds()),
            "booking":result(row["booking_good"],row["booking_total"],BOOKING_TARGET,BOOKING_DEADLINE),
            "payment":result(row["payment_good"],row["payment_total"],PAYMENT_TARGET,PAYMENT_DEADLINE),
            "sagas_needing_review":row["sagas_needing_review"]}


def prometheus(report):
    lines = ["# HELP eventhub_sli_cohort_total Matured operations in the current rolling window.",
             "# TYPE eventhub_sli_cohort_total gauge"]
    for name in ("booking", "payment"):
        lines.append(f'eventhub_sli_cohort_total{{sli="{name}"}} {report[name]["total"]}')
    lines += ["# HELP eventhub_sli_good_total Operations meeting the SLI deadline in the current rolling window.",
              "# TYPE eventhub_sli_good_total gauge"]
    for name in ("booking", "payment"):
        lines.append(f'eventhub_sli_good_total{{sli="{name}"}} {report[name]["good"]}')
    lines += ["# HELP eventhub_sli_ratio Fraction meeting the SLI deadline; absent when the cohort is empty.",
              "# TYPE eventhub_sli_ratio gauge"]
    for name in ("booking", "payment"):
        if report[name]["ratio"] is not None:
            lines.append(f'eventhub_sli_ratio{{sli="{name}"}} {report[name]["ratio"]}')
    lines += ["# HELP eventhub_sagas_needing_review Non-terminal sagas with at least five recorded consecutive failures.",
              "# TYPE eventhub_sagas_needing_review gauge",
              f'eventhub_sagas_needing_review {report["sagas_needing_review"]}']
    return "\n".join(lines) + "\n"
