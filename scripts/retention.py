"""Preview or remove old query logs and their dependent feedback."""

import argparse
import os

import psycopg


def expire(conn, apply):
    with conn.transaction():
        conn.execute("""CREATE TEMP TABLE expired ON COMMIT DROP AS
            SELECT query_id FROM query_log WHERE ts < now()-interval '30 days'""")
        print("Eligible queries", conn.execute("SELECT count(*) FROM expired").fetchone()[0])
        if apply:
            conn.execute(
                "DELETE FROM feedback USING expired WHERE feedback.query_id=expired.query_id"
            )
            conn.execute(
                "DELETE FROM query_log USING expired WHERE query_log.query_id=expired.query_id"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        expire(connection, parser.parse_args().apply)
