"""OI% replaces the 0-100 OI sub-score in everything the operator reads.

Two things are pinned here, and the first is a correctness fix rather than a
cosmetic one:

1. **Alignment.** NSE's Change-in-Open-Interest table reports OI against the
   *previous session's close*. Rising OI therefore means positions were added,
   and which side depends on what price did. On 2026-12-11 every alerted symbol
   had OI rising against the prior close (PIIND +62.62%, KARURVYSYA +28.85%),
   yet the old rule `aligned = pct < 0` for a SELL scored 24 of 25 SELL alerts
   as opposed — the exact case that was short buildup. Rising OI is now aligned
   for both sides; falling OI is the opposed case for a SELL.

2. **OI% is carried and shown.** The raw signed change is captured in
   `edge_detail["oi_pct"]` and displayed in the alert line, the EOD comparison
   and the edge tape, in place of the compressed 0-100 score. Days recorded
   before 2026-12-12 keep the old score+arrow rendering so archived alerts
   still explain themselves.
"""
import unittest

import m16_edge as E
import m16_eod_compare as C
import m16_edge_tape as T


def oi_row(pct, direction=None):
    if direction is None and pct is not None:
        direction = "rise" if pct > 0 else ("fall" if pct < 0 else "flat")
    return dict(pct_oi=pct, direction=direction, change_oi=1, prev_oi=100)


class OiAlignmentTests(unittest.TestCase):
    """The NSE-verified rule: rising OI is fresh positioning in the move."""

    def test_rising_oi_is_aligned_for_a_buy(self):
        score, direction = E.oi_component(oi_row(10.0), "BUY")
        self.assertEqual(direction, "rise")
        self.assertAlmostEqual(score, 66.67, places=2)   # 10/15 of full marks

    def test_the_2026_12_11_seLL_case_is_aligned_not_opposed(self):
        """PIIND +62.62% OI on a SELL was the strongest short-build of the day."""
        score, _direction = E.oi_component(oi_row(62.62), "SELL")
        # Saturated at the 15% cap and NOT cut to 30%, which is what the old
        # `pct < 0` rule did to every rising-OI sell.
        self.assertAlmostEqual(score, 100.0)

    def test_rising_oi_scores_the_same_on_both_sides(self):
        for pct in (2.0, 5.47, 28.85, 62.62):
            buy, _ = E.oi_component(oi_row(pct), "BUY")
            sell, _ = E.oi_component(oi_row(pct), "SELL")
            self.assertAlmostEqual(buy, sell, msg=f"{pct}% differs between sides")

    def test_falling_oi_is_the_opposed_case_for_a_seLL(self):
        """Shorts covering is the trade losing its support, not gaining it."""
        aligned, _ = E.oi_component(oi_row(5.0), "SELL")
        covering, _ = E.oi_component(oi_row(-5.0), "SELL")
        self.assertLess(covering, aligned)
        self.assertAlmostEqual(covering, aligned * 0.3, places=2)

    def test_a_flat_oi_earns_nothing(self):
        self.assertEqual(E.oi_component(oi_row(0.0), "SELL"), (0.0, "flat"))
        self.assertEqual(E.oi_component(oi_row(0.0), "BUY"), (0.0, "flat"))

    def test_no_oi_row_is_none_not_zero(self):
        self.assertEqual(E.oi_component(None, "BUY"), (None, None))
        self.assertEqual(E.oi_component({}, "SELL"), (None, None))


class OiPctCaptureTests(unittest.TestCase):
    def _signals(self, pct):
        import pandas as pd
        bars = pd.DataFrame([dict(dt=pd.Timestamp("2026-12-11T09:15:00+05:30"),
                                  open=100.0, high=101.0, low=99.5, close=100.5,
                                  volume=1000.0)])
        return E.edge_signals(oi_row(pct), bars, "SELL")

    def test_the_raw_change_is_captured_beside_the_score(self):
        result = self._signals(6.34)
        self.assertAlmostEqual(result["detail"]["oi_pct"], 6.34)
        self.assertEqual(result["detail"]["oi_direction"], "rise")

    def test_a_negative_change_keeps_its_sign(self):
        self.assertAlmostEqual(self._signals(-5.25)["detail"]["oi_pct"], -5.25)

    def test_no_feed_leaves_oi_pct_empty(self):
        result = self._signals(None)
        self.assertIsNone(result["detail"]["oi_pct"])


class AlertLineTests(unittest.TestCase):
    """The alert text shows OI% where it used to show a 0-100 score."""

    def test_the_percentage_is_shown_signed(self):
        line, _risk = E.alert_edge_line(dict(
            edge_signals=dict(oi=100.0, volume=40.0),
            edge_detail=dict(oi_direction="rise", oi_pct=62.62)))
        self.assertIn("OI +62.6%", line)
        self.assertNotIn("OI 100", line)

    def test_a_falling_reading_shows_a_minus(self):
        line, _ = E.alert_edge_line(dict(
            edge_signals=dict(oi=10.0), edge_detail=dict(oi_direction="fall", oi_pct=-5.25)))
        self.assertIn("OI -5.2%", line)

    def test_an_archived_event_rebuilds_the_percentage(self):
        """Days before 2026-12-12 have only the score, so the line rebuilds the
        % from it under the rule that produced it. A SELL scoring 14 on a rise
        was a big rise scored small, not a small one."""
        line, _ = E.alert_edge_line(dict(
            side="SELL", edge_signals=dict(oi=14.4, volume=40.0),
            edge_detail=dict(oi_direction="rise")))
        self.assertIn("OI +7.2%", line)          # 14.4 / 0.3 / 100 * 15
        self.assertNotIn("OI 14", line)

    def test_an_archived_buy_rebuilds_without_the_cut(self):
        line, _ = E.alert_edge_line(dict(
            side="BUY", edge_signals=dict(oi=40.0),
            edge_detail=dict(oi_direction="rise")))
        self.assertIn("OI +6.0%", line)          # aligned: no /0.3

    def test_the_score_is_never_printed_when_it_cannot_be_rebuilt(self):
        """`flat` rebuilds to 0.00%, so it reads "OI flat" - and an unreadable
        direction reads "OI n/a". A bare 0-100 number told nobody whether open
        interest rose or fell, so no branch may print one."""
        line, _ = E.alert_edge_line(dict(
            edge_signals=dict(oi=30.0), edge_detail=dict(oi_direction="flat")))
        self.assertIn("OI flat", line)
        self.assertNotIn("OI 30", line)
        line, _ = E.alert_edge_line(dict(
            edge_signals=dict(oi=30.0), edge_detail=dict(oi_direction="sideways")))
        self.assertIn("OI n/a", line)
        self.assertNotIn("OI 30", line)

    def test_an_oi_only_event_renders(self):
        line, _ = E.alert_edge_line(dict(
            side="BUY", edge_signals=dict(oi=30.0), edge_detail=dict(oi_direction="rise")))
        self.assertIn("OI +4.5%", line)

    def test_no_oi_leaves_the_line_as_it_was(self):
        line, _ = E.alert_edge_line(dict(
            edge_signals=dict(volume=40.0), edge_detail=dict()))
        self.assertEqual(line, "Edge · Vol 40")


class CompareAndTapeTests(unittest.TestCase):
    def test_the_sheet_carries_oi_pct_and_the_score_separately(self):
        labels = [label for _key, label in C.COLUMNS]
        self.assertIn("OI%", labels)
        self.assertIn("OIscore", labels)

    def test_the_sheet_reads_oi_pct_from_the_event(self):
        st = dict(date="2026-12-11", audit_bars={}, sector_snapshots=[], outbox={
            "k": dict(status="sent", event=dict(
                id="k", symbol="ACME", side="SELL", kind="DIRECT_BOS_CONFIRMED",
                bar="2026-12-11T10:00:00+05:30", observed="2026-12-11T10:05:00+05:30",
                price=100.0, bos=99.5, edge_signals=dict(oi=100.0),
                edge_detail=dict(oi_direction="rise", oi_pct=28.85)))}) 
        row = C.rows_for_day(st)[0]
        self.assertEqual(row["oi_pct"], "28.85")

    def _legacy(self, score, direction, side):
        st = dict(date="2026-12-11", audit_bars={}, sector_snapshots=[], outbox={
            "k": dict(status="sent", event=dict(
                id="k", symbol="ACME", side=side, kind="DIRECT_BOS_CONFIRMED",
                bar="2026-12-11T10:00:00+05:30", observed="2026-12-11T10:05:00+05:30",
                price=100.0, bos=99.5, edge_signals=dict(oi=score),
                edge_detail=dict(oi_direction=direction)))})
        return C.rows_for_day(st)[0]["oi_pct"]

    def test_the_shared_helper_is_the_one_single_source(self):
        """Compare and the alert line must not each carry their own rebuild."""
        self.assertEqual(E.oi_pct_from_score(40.0, "rise", "BUY"), 6.0)
        self.assertIsNone(E.oi_pct_from_score(None, "rise", "BUY"))
        # `flat` is a reading (0.00%), not an unknown: returning None made the
        # alert print "OI n/a" for a day the feed had said nothing moved.
        self.assertEqual(E.oi_pct_from_score(40.0, "flat", "BUY"), 0.0)
        self.assertIsNone(E.oi_pct_from_score(40.0, "sideways", "BUY"))

    def test_a_legacy_event_is_rebuilt_under_the_rule_that_made_it(self):
        """Legacy scores predate the fix, so they are inverted under the OLD
        rule: rising OI was aligned on a BUY and opposed on a SELL. The side
        is load-bearing -- `fall 60` is 6% on a BUY and 15%-capped-opposed
        (60/0.3 = 200) on a SELL."""
        self.assertEqual(self._legacy(40.0, "rise", "BUY"), "6.00")
        self.assertEqual(self._legacy(40.0, "fall", "BUY"), "-15.00")
        self.assertEqual(self._legacy(60.0, "fall", "SELL"), "-9.00")
        self.assertEqual(self._legacy(9.0, "fall", "SELL"), "-1.35")

    def test_a_legacy_opposed_score_saturates_at_the_cap(self):
        """Opposed magnitudes divide by 0.3 before the 15% clamp; clamping
        after that division would invent -30% or more. 50/0.3 = 167 and
        20/0.3 = 67 (10%), which shows the clamp bites where it should."""
        self.assertEqual(self._legacy(60.0, "rise", "SELL"), "15.00")
        self.assertEqual(self._legacy(50.0, "fall", "BUY"), "-15.00")
        self.assertEqual(self._legacy(100.0, "fall", "BUY"), "-15.00")

    def test_the_tape_columns_fit_the_page_and_dont_break_the_number(self):
        """A 6pt cell padding broke "+62.62%" mid-number in a 34pt column; the
        widest signed value the tape can show is "+15.00%", but the raw figure
        is shown unclamped, so budget for a 62.62% reading."""
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfbase import pdfmetrics
        import m16_edge_tape as _T
        self.assertLessEqual(sum(_T._COL_WIDTHS), 439)
        self.assertEqual(len(_T._COL_WIDTHS), 14)
        font = _T._font()
        small = ParagraphStyle("s", fontName=font, fontSize=6.5, leading=8.5)
        # 2pt padding a side is what _signal_table sets; 32pt of room.
        self.assertLess(pdfmetrics.stringWidth("+62.62%", font, 6.5), 36 - 4)
        self.assertLess(pdfmetrics.stringWidth("OI% last", font, 6.5), 36 - 4)
        self.assertLess(pdfmetrics.stringWidth("-15.00%", font, 6.5), 36 - 4)

    def test_the_audit_ledger_states_oi_pct(self):
        import m16_audit as A
        self.assertEqual(A.oi_text(dict(edge_detail=dict(oi_pct=62.62))), "OI +62.62%")
        self.assertEqual(A.oi_text(dict(side="SELL", edge_signals=dict(oi=14.4),
                                        edge_detail=dict(oi_direction="rise"))), "OI +7.20%")
        self.assertEqual(A.oi_text(dict(edge_detail=dict(oi_pct=0.0))), "OI flat")
        self.assertEqual(A.oi_text(dict(edge_detail=dict(oi_pct=15.0))), "OI +15.00% (capped)")
        # No reading at all: say so, so the ledger column never reads as a gap.
        self.assertEqual(A.oi_text(dict()), "OI n/a")

    def test_the_tape_carries_oi_pct_per_stock(self):
        self.assertTrue(hasattr(T, "_oi_pct"))
        self.assertAlmostEqual(T._oi_pct({"edge_detail": dict(oi_pct=6.34)}), 6.34)
        self.assertIsNone(T._oi_pct({"edge_detail": {}}))


if __name__ == "__main__":
    unittest.main()
