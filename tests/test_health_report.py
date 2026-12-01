import unittest
from decimal import Decimal
from unittest.mock import MagicMock

from src.health_report import collect_health


class HealthReportTests(unittest.TestCase):
    def connections(self, source, warehouse_results):
        mysql = MagicMock()
        mysql.cursor.return_value.__enter__.return_value.fetchone.return_value = source
        postgres = MagicMock()
        postgres.cursor.return_value.__enter__.return_value.fetchone.side_effect = warehouse_results
        return mysql, postgres

    def test_healthy_snapshot_has_zero_lag(self):
        mysql, postgres = self.connections(
            (110, Decimal("110"), 0),
            [(110,), (110,), (110, 110, 0), (110, 110)],
        )
        report = collect_health(mysql, postgres)
        self.assertEqual(report["status"], "healthy")
        self.assertTrue(report["healthy"])
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["ingestion_lag"], 0)
        self.assertEqual(report["mart_lag"], 0)

    def test_pending_rows_exceed_zero_lag_slo(self):
        mysql, postgres = self.connections(
            (110, 110, 5),
            [(105,), (100,), (105, 105, 5), (100, 100)],
        )
        report = collect_health(mysql, postgres)
        self.assertEqual(report["status"], "degraded")
        self.assertFalse(report["healthy"])
        self.assertEqual(report["ingestion_lag"], 5)
        self.assertEqual(report["mart_lag"], 5)
        self.assertIn("ingestion lag exceeds its SLO", report["issues"])
        self.assertIn("mart lag exceeds its SLO", report["issues"])

    def test_sparse_ids_are_healthy_within_configured_slo(self):
        mysql, postgres = self.connections(
            (110, 310, 5),
            [(205,), (100,), (105, 205, 5), (100, 100)],
        )
        report = collect_health(
            mysql,
            postgres,
            max_ingestion_lag=5,
            max_mart_lag=5,
        )
        self.assertTrue(report["healthy"])
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["max_ingestion_lag"], 5)
        self.assertEqual(report["max_mart_lag"], 5)

    def test_inconsistent_count_gap_is_degraded_within_slo(self):
        mysql, postgres = self.connections(
            (110, 110, 5),
            [(105,), (100,), (104, 105, 4), (100, 100)],
        )
        report = collect_health(
            mysql,
            postgres,
            max_ingestion_lag=5,
            max_mart_lag=5,
        )
        self.assertFalse(report["healthy"])
        self.assertIn(
            "source-to-raw count gap does not match ingestion lag",
            report["issues"],
        )

    def test_negative_lag_limit_is_rejected(self):
        mysql, postgres = self.connections((0, 0, 0), [])
        with self.assertRaisesRegex(ValueError, "non-negative"):
            collect_health(mysql, postgres, max_ingestion_lag=-1)

    def test_missing_watermark_fails_explicitly(self):
        mysql, postgres = self.connections(
            (0, 0, 0),
            [None, (0,)],
        )
        with self.assertRaisesRegex(RuntimeError, "watermark is missing"):
            collect_health(mysql, postgres)


if __name__ == "__main__":
    unittest.main()
