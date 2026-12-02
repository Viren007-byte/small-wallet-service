import argparse
from contextlib import closing
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import sqlite3
from urllib.parse import urlsplit


MAX_INTEGER = 2**63 - 1


class WalletError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def positive_integer(value, field):
    if type(value) is not int or not 1 <= value <= MAX_INTEGER:
        raise WalletError(HTTPStatus.BAD_REQUEST, f"{field} must be a positive integer up to {MAX_INTEGER}")
    return value


class Wallet:
    def __init__(self, database):
        self.database = database
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id INTEGER PRIMARY KEY,
                    balance_paise INTEGER NOT NULL DEFAULT 0
                        CHECK (typeof(balance_paise) = 'integer' AND balance_paise >= 0)
                )
            """)

    def create_account(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            cursor = connection.execute("INSERT INTO accounts DEFAULT VALUES")
            return {"account_id": cursor.lastrowid, "balance_paise": 0}

    def balance(self, account_id):
        with closing(sqlite3.connect(self.database)) as connection:
            return {"account_id": account_id, "balance_paise": self._balance(connection, account_id)}

    def deposit(self, account_id, amount):
        positive_integer(amount, "amount_paise")
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            balance = self._balance(connection, account_id)
            updated = self._credit(connection, account_id, balance, amount)
            return {"account_id": account_id, "balance_paise": updated}

    def transfer(self, source_id, destination_id, amount):
        positive_integer(source_id, "from_account_id")
        positive_integer(destination_id, "to_account_id")
        positive_integer(amount, "amount_paise")
        if source_id == destination_id:
            raise WalletError(HTTPStatus.BAD_REQUEST, "Transfer accounts must be different")

        with closing(sqlite3.connect(self.database)) as connection, connection:
            # Acquire the write lock before reading either balance.
            connection.execute("BEGIN IMMEDIATE")
            source_balance = self._balance(connection, source_id)
            destination_balance = self._balance(connection, destination_id)
            if source_balance < amount:
                raise WalletError(HTTPStatus.CONFLICT, "Insufficient funds")
            updated_source = source_balance - amount
            connection.execute(
                "UPDATE accounts SET balance_paise = ? WHERE id = ?",
                (updated_source, source_id),
            )
            updated_destination = self._credit(connection, destination_id, destination_balance, amount)
            return {
                "from_account_id": source_id,
                "to_account_id": destination_id,
                "amount_paise": amount,
                "from_balance_paise": updated_source,
                "to_balance_paise": updated_destination,
            }

    @staticmethod
    def _balance(connection, account_id):
        row = connection.execute("SELECT balance_paise FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            raise WalletError(HTTPStatus.NOT_FOUND, f"Account {account_id} does not exist")
        return row[0]

    @staticmethod
    def _credit(connection, account_id, balance, amount):
        updated = balance + amount
        if updated > MAX_INTEGER:
            raise WalletError(HTTPStatus.CONFLICT, "Balance limit exceeded")
        connection.execute("UPDATE accounts SET balance_paise = ? WHERE id = ?", (updated, account_id))
        return updated


class WalletHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self._handle()

    def do_POST(self):
        self._handle()

    def _handle(self):
        try:
            status, payload = self._dispatch()
        except WalletError as exc:
            status, payload = exc.status, {"error": str(exc)}
        except (UnicodeError, ValueError, RecursionError):
            status, payload = HTTPStatus.BAD_REQUEST, {"error": "Invalid request"}
        except sqlite3.Error as exc:
            self.log_error("Database error: %s", exc)
            status, payload = HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "Database error"}
            if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
                status, payload = HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Database is busy"}
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _dispatch(self):
        path = urlsplit(self.path).path
        wallet = self.server.wallet
        if self.command == "POST" and path == "/accounts":
            return HTTPStatus.CREATED, wallet.create_account()
        if self.command == "POST" and path == "/transfers":
            body = self._json()
            return HTTPStatus.OK, wallet.transfer(
                body.get("from_account_id"), body.get("to_account_id"), body.get("amount_paise")
            )

        account = re.fullmatch(r"/accounts/([1-9][0-9]{0,18})(/deposits)?", path)
        if account:
            account_id = positive_integer(int(account[1]), "account_id")
            if self.command == "GET" and account[2] is None:
                return HTTPStatus.OK, wallet.balance(account_id)
            if self.command == "POST" and account[2] == "/deposits":
                return HTTPStatus.OK, wallet.deposit(account_id, self._json().get("amount_paise"))
        raise WalletError(HTTPStatus.NOT_FOUND, "Route not found")

    def _json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if not 1 <= length <= 4096:
            raise WalletError(HTTPStatus.BAD_REQUEST, "Expected a JSON body of 1 to 4096 bytes")
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(body, dict):
            raise WalletError(HTTPStatus.BAD_REQUEST, "Expected a JSON object")
        return body


class WalletServer(ThreadingHTTPServer):
    def __init__(self, address, wallet):
        self.wallet = wallet
        super().__init__(address, WalletHandler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(10)
        return connection, address


def main():
    parser = argparse.ArgumentParser(description="Run the wallet HTTP API")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--db", default="wallet.sqlite3")
    args = parser.parse_args()
    with WalletServer(("127.0.0.1", args.port), Wallet(args.db)) as server:
        print(f"Wallet API listening on http://127.0.0.1:{server.server_port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
