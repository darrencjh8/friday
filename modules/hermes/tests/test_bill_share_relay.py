import base64
import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "bill_share_relay", Path(__file__).parents[1] / "scripts" / "bill-share-relay.py")
relay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(relay)

SGT = timezone(timedelta(hours=8))
CFG = {"sender": "owner@example.com", "recipient": "payer@example.com",
       "greeting": "Hi Alex,", "mention": "@alex_example"}
GROUP = "telegram:-1234567"
OWNER_DM = "telegram:7654321"


def bill_html(month="March 2027", greeting="Hi Alex,", items=(("Rent", "500.00"), ("Water", "20.10"),
              ("Power", "30.25")), subtotals=("500.00", "50.35"), total="550.35"):
    rent, utils = items[0], items[1:]
    cell = '<td style="padding:8px">%s</td>'
    row = lambda name, amt: "<tr>%s%s</tr>" % (cell % name, cell % ("$" + amt))  # noqa: E731
    sub = lambda label, amt: '<tr><td style="text-align:right"><em>%s</em></td><td><em>$%s</em></td></tr>' % (label, amt)  # noqa: E731
    body = ['<tr><td colspan="2"><strong>Rent</strong></td></tr>', row(*rent), sub("Rent Subtotal:", subtotals[0]),
            '<tr><td colspan="2"><strong>Utilities &amp; Others</strong></td></tr>']
    body += [row(*i) for i in utils] + [sub("Utilities Subtotal:", subtotals[1])]
    return ('<div><h3>%s</h3><p>All bills for <strong>%s</strong> are processed.</p><table>'
            '<thead><tr><th>Vendor</th><th>Your Share</th></tr></thead><tbody>%s</tbody>'
            '<tfoot><tr><td><strong>GRAND TOTAL:</strong></td><td><strong>$%s</strong></td></tr></tfoot>'
            '</table></div>' % (greeting, month, "".join(body), total))


def make_msg(mid="m1", subject="Monthly Bill Summary - March 2027", to="payer@example.com",
             frm="owner@example.com", cc="", html=None, sent=datetime(2027, 3, 26, 8, 50, tzinfo=SGT),
             labels=("SENT",)):
    headers = [{"name": "From", "value": frm}, {"name": "To", "value": to},
               {"name": "Subject", "value": subject}]
    if cc:
        headers.append({"name": "Cc", "value": cc})
    data = base64.urlsafe_b64encode((html or bill_html()).encode()).decode().rstrip("=")
    return {"id": mid, "labelIds": list(labels), "internalDate": str(int(sent.timestamp() * 1000)),
            "payload": {"mimeType": "multipart/alternative", "headers": headers, "parts": [
                {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(b"Please enable HTML email.").decode()}},
                {"mimeType": "text/html", "body": {"data": data}}]}}


class ParseBillTest(unittest.TestCase):
    def test_valid_bill(self):
        bill = relay.parse_bill(make_msg(), CFG)
        self.assertEqual(bill["key"], "2027-03")
        self.assertEqual([n for n, _ in bill["items"]], ["Rent", "Water", "Power"])
        self.assertEqual(str(bill["total"]), "550.35")

    def test_render_tags_first_and_uses_email_total(self):
        text = relay.render(relay.parse_bill(make_msg(), CFG), CFG)
        lines = text.splitlines()
        self.assertEqual(lines[0], "@alex_example")
        self.assertIn("Monthly Bill Summary – March 2027", lines[1])
        self.assertIn("Water: $20.10", lines)
        self.assertEqual(lines[-1], "Total payable: $550.35")

    def test_render_without_mention(self):
        text = relay.render(relay.parse_bill(make_msg(), CFG), dict(CFG, mention=""))
        self.assertTrue(text.startswith("🧾"))

    def test_rounding_drift_of_a_cent_per_item_is_accepted(self):
        html = bill_html(subtotals=("500.00", "50.34"), total="550.34")
        self.assertEqual(str(relay.parse_bill(make_msg(html=html), CFG)["total"]), "550.34")

    def test_rejections(self):
        cases = {
            "forward": make_msg(subject="Fwd: Monthly Bill Summary - March 2027"),
            "other greeting": make_msg(html=bill_html(greeting="Hi Sam,")),
            "other recipient": make_msg(to="someone@example.com"),
            "extra recipient": make_msg(to="payer@example.com, someone@example.com"),
            "cc": make_msg(cc="someone@example.com"),
            "other sender": make_msg(frm="someone@example.com"),
            "not sent": make_msg(labels=("INBOX",)),
            "body month": make_msg(html=bill_html(month="February 2027")),
            "sent month": make_msg(sent=datetime(2027, 4, 2, 9, 0, tzinfo=SGT)),
            "items do not add up": make_msg(html=bill_html(subtotals=("500.00", "60.35"), total="560.35")),
            "subtotals do not add up": make_msg(html=bill_html(subtotals=("500.00", "50.00"))),
            "bad amount": make_msg(html=bill_html(total="550.3")),
            "no total": make_msg(html=bill_html().replace("GRAND TOTAL:", "TOTAL")),
        }
        for name, msg in cases.items():
            with self.subTest(name), self.assertRaises(relay.Fail):
                relay.parse_bill(msg, CFG)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "cron").mkdir()
        (self.home / "bill-share-relay").mkdir()
        self.write_config(CFG)
        self.set_job()
        self.env = patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        self.env.start()
        self.msgs = [make_msg()]

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_config(self, cfg):
        (self.home / "bill-share-relay" / "config.json").write_text(json.dumps(cfg))

    def set_job(self, deliver=GROUP, failure=OWNER_DM, status=None, error=None):
        job = {"name": "bill-share-relay", "deliver": deliver, "failure_deliver": failure,
               "last_status": status, "last_delivery_error": error}
        (self.home / "cron" / "jobs.json").write_text(json.dumps({"jobs": [job]}))

    def run_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            relay.main(list(argv), fetch=lambda cfg: self.msgs)
        return out.getvalue()

    def state(self):
        return json.loads((self.home / "bill-share-relay" / "state.json").read_text())

    def test_sends_once_then_confirms_delivery(self):
        first = self.run_main()
        self.assertTrue(first.startswith("@alex_example\n"))
        self.assertEqual(self.state()["sent"]["2027-03"]["status"], "pending")
        self.set_job(status="ok")
        self.assertEqual(self.run_main(), "")
        self.assertEqual(self.state()["sent"]["2027-03"]["status"], "delivered")
        self.assertEqual(self.run_main(), "")

    def test_failed_delivery_is_resent_next_run(self):
        self.run_main()
        self.set_job(status="delivery_failed", error="network")
        with self.assertRaises(relay.Fail):
            self.run_main()
        self.assertNotIn("2027-03", self.state()["sent"])
        self.set_job(status="error")  # the failing run is now the latest one
        self.assertTrue(self.run_main().startswith("@alex_example"))

    def test_unconfirmed_delivery_waits(self):
        self.run_main()
        self.set_job(status="delivery_queued")
        with self.assertRaises(relay.Fail):
            self.run_main()
        self.assertEqual(self.state()["sent"]["2027-03"]["status"], "pending")

    def test_second_email_for_a_month_alerts_once_and_is_not_sent(self):
        self.run_main()
        self.set_job(status="ok")
        self.run_main()
        self.msgs.append(make_msg(mid="m2", html=bill_html(subtotals=("500.00", "60.00"), total="560.00",
                                                           items=(("Rent", "500.00"), ("Water", "60.00")))))
        with self.assertRaises(relay.Fail):
            self.run_main()
        self.assertEqual(self.run_main(), "")

    def test_one_bill_per_run(self):
        self.msgs = [make_msg(mid="a", subject="Monthly Bill Summary - February 2027",
                              html=bill_html(month="February 2027"), sent=datetime(2027, 2, 26, 8, 50, tzinfo=SGT)),
                     make_msg(mid="b")]
        self.assertIn("February 2027", self.run_main())
        self.set_job(status="ok")
        self.assertIn("March 2027", self.run_main())

    def test_bad_bill_prints_nothing(self):
        self.msgs = [make_msg(html=bill_html(greeting="Hi Sam,"))]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(relay.Fail):
            relay.main([], fetch=lambda cfg: self.msgs)
        self.assertEqual(out.getvalue(), "")

    def test_no_mail_is_silent(self):
        self.msgs = []
        self.assertEqual(self.run_main(), "")

    def test_refuses_when_failures_would_reach_the_group(self):
        for deliver, failure in ((GROUP, GROUP), (GROUP, ""), (OWNER_DM, OWNER_DM)):
            with self.subTest(deliver=deliver, failure=failure):
                self.set_job(deliver=deliver, failure=failure)
                with self.assertRaises(relay.Fail):
                    self.run_main()

    def test_refuses_without_valid_config(self):
        (self.home / "bill-share-relay" / "config.json").unlink()
        with self.assertRaises(relay.Fail):
            self.run_main()
        self.write_config(dict(CFG, recipient=""))
        with self.assertRaises(relay.Fail):
            self.run_main()

    def test_dry_run_records_nothing(self):
        out = self.run_main("--dry-run")
        self.assertIn("DRY RUN", out)
        self.assertFalse((self.home / "bill-share-relay" / "state.json").exists())


if __name__ == "__main__":
    unittest.main()
