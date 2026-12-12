import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "plugins" / "dots"))
import pair_relay

PairRelay = pair_relay.PairRelay
MAX_BODY_BYTES = pair_relay.MAX_BODY_BYTES
MAX_DEPOSITS = pair_relay.MAX_DEPOSITS
TTL_SECONDS = pair_relay.TTL_SECONDS

ID = "A" * 22
DEPOSIT = {"v": 1, "epk": "abc_-", "iv": "def=", "ct": "ghi"}


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class PairRelayTest(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.relay = PairRelay(clock=self.clock)

    def test_a_deposit_is_read_once_with_unknown_fields_dropped(self):
        body = json.dumps({**DEPOSIT, "extra": "x"}).encode()
        self.assertEqual(201, self.relay.post(ID, body))
        status, text = self.relay.get(ID)
        self.assertEqual(200, status)
        self.assertEqual(DEPOSIT, json.loads(text))
        self.assertEqual((204, None), self.relay.get(ID))

    def test_nothing_deposited_yet_is_204(self):
        self.assertEqual((204, None), self.relay.get(ID))

    def test_a_second_deposit_on_the_same_id_is_refused(self):
        self.relay.post(ID, json.dumps(DEPOSIT).encode())
        self.assertEqual(409, self.relay.post(ID, json.dumps(DEPOSIT).encode()))

    def test_a_deposit_expires(self):
        self.relay.post(ID, json.dumps(DEPOSIT).encode())
        self.clock.now += TTL_SECONDS
        self.assertEqual((204, None), self.relay.get(ID))

    def test_bad_ids_and_bodies_are_refused(self):
        self.assertEqual((400, None), self.relay.get("short"))
        self.assertEqual(400, self.relay.post("x" * 23, json.dumps(DEPOSIT).encode()))
        self.assertEqual(400, self.relay.post(ID, b"not json"))
        self.assertEqual(400, self.relay.post(ID, b"[1]"))
        self.assertEqual(400, self.relay.post(ID, json.dumps({**DEPOSIT, "ct": "no spaces"}).encode()))
        self.assertEqual(413, self.relay.post(ID, b" " * (MAX_BODY_BYTES + 1)))

    def test_a_full_relay_refuses_new_deposits(self):
        for i in range(MAX_DEPOSITS):
            self.assertEqual(201, self.relay.post(f"{i:022d}", json.dumps(DEPOSIT).encode()))
        self.assertEqual(503, self.relay.post(ID, json.dumps(DEPOSIT).encode()))
        self.clock.now += TTL_SECONDS
        self.assertEqual(201, self.relay.post(ID, json.dumps(DEPOSIT).encode()))


if __name__ == "__main__":
    unittest.main()
