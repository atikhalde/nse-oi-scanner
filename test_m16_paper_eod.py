"""Offline safety tests for the separate M16 EOD paper-report delivery path."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analysis import paper_report_eod as eod
from test_m16_paper_report import choch, make_state, m6_state

DAY = "2026-12-30"
NOW = f"{DAY}T16:00:00+05:30"


def inputs(root, day=DAY):
    """Create a small complete tape without touching either live state file."""
    state = json.loads(json.dumps(make_state()).replace("2026-12-29", day))
    bars = state["audit_bars"]["TEST"]
    source_key = f"{day}T10:25:00+05:30"
    late_key = f"{day}T15:25:00+05:30"
    late = dict(bars[source_key])
    late["dt"] = late_key
    bars[late_key] = late
    m6 = m6_state([choch()])
    m6["date"] = day
    m6["eod_done"] = True
    state_path, m6_path = root / "state16.json", root / "state6.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    m6_path.write_text(json.dumps(m6), encoding="utf-8")
    (root / "fno_universe.csv").write_text(
        "symbol,securityId\nTEST,1\nMISSING,2\n", encoding="utf-8")
    return state_path, m6_path


def arguments(state_path, m6_path, output, receipt, mode="manual", now=NOW):
    return [
        "--state16", str(state_path), "--state6", str(m6_path),
        "--output", str(output), "--receipt", str(receipt),
        "--mode", mode, "--now", now, "--source-revision", "test-source-sha",
        "--fno-universe", str(state_path.parent / "fno_universe.csv"),
    ]


class PaperEodDeliveryTests(unittest.TestCase):
    def test_manual_send_uses_only_m16_primary_and_records_hashed_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.dict(os.environ, {
                    "M16_BOT_TOKEN": "primary-token", "M16_CHAT_ID": "primary-chat"}), \
                    patch.object(eod.tg, "send_document_to", return_value=True) as send:
                status = eod.main(arguments(state_path, m6_path, output, receipt))
            self.assertEqual(status, 0)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[:2], ("primary-token", "primary-chat"))
            self.assertTrue(output.exists())
            saved = json.loads(receipt.read_text())
            self.assertEqual(saved["status"], "sent")
            self.assertEqual(saved["destination"], "M16 primary")
            self.assertEqual(saved["target_id"], eod.target_id("primary-token", "primary-chat"))
            serialized = json.dumps(saved)
            self.assertNotIn("primary-token", serialized)
            self.assertNotIn("primary-chat", serialized)

    def test_failed_send_is_recorded_and_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.dict(os.environ, {
                    "M16_BOT_TOKEN": "primary-token", "M16_CHAT_ID": "primary-chat"}), \
                    patch.object(eod.tg, "send_document_to", return_value=False), \
                    patch.object(eod.tg, "last_fail", return_value="sendDocument HTTP 404"):
                status = eod.main(arguments(state_path, m6_path, output, receipt))
            self.assertEqual(status, 1)
            saved = json.loads(receipt.read_text())
            self.assertEqual(saved["status"], "failed")
            self.assertIn("404", saved["error"])

    def test_sent_receipt_prevents_a_duplicate_manual_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            output, receipt = root / "report.pdf", root / "receipt.json"
            receipt.write_text(json.dumps({
                "date": DAY, "destination": "M16 primary", "status": "sent"}))
            with patch.dict(os.environ, {
                    "M16_BOT_TOKEN": "primary-token", "M16_CHAT_ID": "primary-chat"}), \
                    patch.object(eod.tg, "send_document_to") as send:
                status = eod.main(arguments(state_path, m6_path, output, receipt))
            self.assertEqual(status, 0)
            send.assert_not_called()
            self.assertFalse(output.exists())

    def test_uncertain_sending_receipt_is_not_blindly_resent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            output, receipt = root / "report.pdf", root / "receipt.json"
            receipt.write_text(json.dumps({
                "date": DAY, "destination": "M16 primary", "status": "sending"}))
            with patch.dict(os.environ, {
                    "M16_BOT_TOKEN": "primary-token", "M16_CHAT_ID": "primary-chat"}), \
                    patch.object(eod.tg, "send_document_to") as send:
                status = eod.main(arguments(state_path, m6_path, output, receipt, mode="auto"))
            self.assertEqual(status, 0)
            send.assert_not_called()

    def test_stale_state_is_skipped_by_automatic_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root, day="2026-12-29")
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.object(eod.tg, "send_document_to") as send:
                status = eod.main(arguments(
                    state_path, m6_path, output, receipt, mode="auto"))
            self.assertEqual(status, 0)
            send.assert_not_called()
            self.assertFalse(output.exists())

    def test_incomplete_m6_session_is_not_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            m6 = json.loads(m6_path.read_text())
            m6["eod_done"] = False
            m6_path.write_text(json.dumps(m6))
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.object(eod.tg, "send_document_to") as send:
                status = eod.main(arguments(state_path, m6_path, output, receipt, mode="auto"))
            self.assertEqual(status, 0)
            send.assert_not_called()
            self.assertFalse(output.exists())

    def test_automatic_run_sends_a_current_complete_tape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.dict(os.environ, {
                    "M16_BOT_TOKEN": "primary-token", "M16_CHAT_ID": "primary-chat"}), \
                    patch.object(eod.tg, "send_document_to", return_value=True) as send:
                status = eod.main(arguments(state_path, m6_path, output, receipt, mode="auto"))
            self.assertEqual(status, 0)
            send.assert_called_once()
            self.assertEqual(json.loads(receipt.read_text())["status"], "sent")

    def test_morning_m16_tape_is_not_sent_as_eod(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            state = json.loads(state_path.read_text())
            state["audit_bars"]["TEST"].pop(f"{DAY}T15:25:00+05:30")
            state_path.write_text(json.dumps(state))
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.object(eod.tg, "send_document_to") as send:
                status = eod.main(arguments(state_path, m6_path, output, receipt, mode="auto"))
            self.assertEqual(status, 0)
            send.assert_not_called()
            self.assertFalse(output.exists())

    def test_dry_run_renders_without_credentials_receipt_or_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_path, m6_path = inputs(root)
            output, receipt = root / "report.pdf", root / "receipt.json"
            with patch.dict(os.environ, {"M16_BOT_TOKEN": "", "M16_CHAT_ID": ""}), \
                    patch.object(eod.tg, "send_document_to") as send:
                status = eod.main(arguments(
                    state_path, m6_path, output, receipt, mode="dry-run",
                    now=f"{DAY}T09:00:00+05:30"))
            self.assertEqual(status, 0)
            self.assertTrue(output.exists())
            self.assertFalse(receipt.exists())
            send.assert_not_called()

    def test_workflow_is_triggered_by_live_workflows_and_names_only_primary_secrets(self):
        workflow = (Path(__file__).parent / ".github/workflows/16_paper_compare_eod.yml").read_text()
        self.assertIn("workflow_run:", workflow)
        self.assertIn("16. LIVE M16", workflow)
        self.assertIn("6. LIVE M6", workflow)
        self.assertIn("M16_BOT_TOKEN: ${{ secrets.M16_BOT_TOKEN }}", workflow)
        self.assertIn("M16_CHAT_ID: ${{ secrets.M16_CHAT_ID }}", workflow)
        self.assertNotIn("M16_BOT_TOKEN_2", workflow)
        self.assertNotIn("M16_CHAT_ID_2", workflow)
        self.assertNotIn("m16_runner.py", workflow)
        self.assertNotIn("m6_runner.py", workflow)


if __name__ == "__main__":
    unittest.main()
