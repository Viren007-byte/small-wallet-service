from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from wallet import MAX_INTEGER, Wallet, WalletServer


class WalletAPITest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "test.sqlite3"
        server = WalletServer(("127.0.0.1", 0), Wallet(self.database))
        self.addCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def request(self, method, path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        request = Request(self.url + path, body, {"Content-Type": "application/json"}, method=method)
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    def account(self):
        status, body = self.request("POST", "/accounts")
        self.assertEqual(status, 201)
        self.assertEqual(body["balance_paise"], 0)
        return body["account_id"]

    def deposit(self, account_id, amount):
        status, body = self.request("POST", f"/accounts/{account_id}/deposits", {"amount_paise": amount})
        self.assertEqual(status, 200)
        self.assertEqual(body["balance_paise"], amount)

    def balance(self, account_id):
        status, body = self.request("GET", f"/accounts/{account_id}")
        self.assertEqual(status, 200)
        return body["balance_paise"]

    def transfer(self, source, destination, amount):
        return self.request("POST", "/transfers", {
            "from_account_id": source, "to_account_id": destination, "amount_paise": amount,
        })

    def test_transfer_updates_both_balances(self):
        source, destination = self.account(), self.account()
        self.deposit(source, 1000)
        self.deposit(destination, 50)
        status, body = self.transfer(source, destination, 350)
        self.assertEqual(status, 200)
        self.assertEqual((body["from_balance_paise"], body["to_balance_paise"]), (650, 400))
        self.assertEqual((self.balance(source), self.balance(destination)), (650, 400))
        self.assertEqual(Wallet(self.database).balance(destination)["balance_paise"], 400)

    def test_insufficient_funds_leaves_both_balances_unchanged(self):
        source, destination = self.account(), self.account()
        self.deposit(source, 100)
        self.deposit(destination, 50)
        self.assertEqual(self.transfer(source, destination, 101), (409, {"error": "Insufficient funds"}))
        self.assertEqual((self.balance(source), self.balance(destination)), (100, 50))

    def test_destination_overflow_rolls_back_the_debit(self):
        source, destination = self.account(), self.account()
        self.deposit(source, 5)
        self.deposit(destination, MAX_INTEGER)
        self.assertEqual(self.transfer(source, destination, 5), (409, {"error": "Balance limit exceeded"}))
        self.assertEqual((self.balance(source), self.balance(destination)), (5, MAX_INTEGER))

    def test_concurrent_transfers_conserve_total(self):
        source, first, second = self.account(), self.account(), self.account()
        self.deposit(source, 100)
        barrier = Barrier(6)

        def transfer(destination):
            barrier.wait(timeout=10)
            return self.transfer(source, destination, 25)[0]

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(transfer, [first, second] * 3))
        self.assertCountEqual(statuses, [200] * 4 + [409] * 2)
        balances = [self.balance(account) for account in (source, first, second)]
        self.assertEqual(balances[0], 0)
        self.assertEqual(sum(balances), 100)


if __name__ == "__main__":
    unittest.main()
