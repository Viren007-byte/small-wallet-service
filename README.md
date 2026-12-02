# Small Wallet Service

A JSON HTTP API for accounts with balances stored as integer paise.

## Run

With Python 3.10 or newer, run `python wallet.py` and connect to `http://127.0.0.1:8000`. The service creates `wallet.sqlite3` in the current directory. Use `--db PATH` or `--port PORT` to override the defaults.

Run the tests with `python -m unittest -v`.

## API

| Method and path | JSON request body | Success |
| --- | --- | --- |
| `POST /accounts` | None | `201` with `account_id` and `balance_paise`, initially zero |
| `POST /accounts/{account_id}/deposits` | `{"amount_paise": 1000}` | `200` with `account_id` and the updated `balance_paise` |
| `POST /transfers` | `{"from_account_id": 1, "to_account_id": 2, "amount_paise": 350}` | `200` with both account IDs, `amount_paise`, `from_balance_paise`, and `to_balance_paise` |
| `GET /accounts/{account_id}` | None | `200` with `account_id` and `balance_paise` |

Send JSON bodies with `Content-Type: application/json`. Amounts must be positive integers and transfers require two distinct accounts. Errors return a JSON object with an `error` field. Invalid input returns `400`, unknown accounts return `404`, and insufficient funds or balance overflow return `409`.

SQLite stores balances across restarts. A transfer acquires the SQLite write lock before reading the balances and commits both updates in one transaction. The tests cover a successful transfer, insufficient funds, rollback when the recipient would overflow, and concurrent transfers from a shared account.

Each accepted POST is a new operation. A repeated deposit or transfer can apply again.
