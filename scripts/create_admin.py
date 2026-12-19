"""Create the owner's admin account, or give an existing account a new password and the admin role.

    python -m scripts.create_admin           # this PC's accounts (data/accounts.db)
    python -m scripts.create_admin --azure   # the public site's accounts (Azure Table Storage)

It asks for the email, then the password twice without showing it. The password is never printed,
logged or saved: only its scrypt hash is stored (api/accounts.py).

--azure signs in as the `az login` account on this PC, like ingestion/azure_upload.py, and writes
to the table in SPORTS_ACCOUNTS_URL (.env) or, without it, the `accounts` table of the storage
account in SPORTS_UPLOAD_BLOB_URL.
"""
import argparse
import getpass
import os
import sys
from urllib.parse import urlparse

from dotenv import load_dotenv

import database.db as db
from api import accounts


def azure_table_url(env=None):
    """SPORTS_ACCOUNTS_URL, or https://<account>.table.core.windows.net/accounts from the upload's blob URL."""
    env = os.environ if env is None else env
    url = (env.get(accounts.ACCOUNTS_URL_SETTING) or "").strip()
    if url:
        return url
    blob = (env.get("SPORTS_UPLOAD_BLOB_URL") or "").strip()
    host = urlparse(blob).hostname or ""
    if not host.endswith(".blob.core.windows.net"):
        raise SystemExit("Set SPORTS_ACCOUNTS_URL (or SPORTS_UPLOAD_BLOB_URL) in .env for --azure.")
    return f"https://{host.split('.')[0]}.table.core.windows.net/accounts"


def main(argv=None, ask=input, ask_secret=getpass.getpass, store=None):
    parser = argparse.ArgumentParser(description="Create the owner's admin account.")
    parser.add_argument("--azure", action="store_true", help="the public site's accounts, not this PC's")
    args = parser.parse_args(argv)
    if store is None:
        if args.azure:
            load_dotenv(db.PROJECT_ROOT / ".env")
            from azure.identity import AzureCliCredential

            url = azure_table_url()
            store = accounts.TableAccounts(url, credential=AzureCliCredential())
            where = url
        else:
            store = accounts.SqliteAccounts()
            where = str(accounts.LOCAL_FILE)
    else:
        where = "the given store"

    email = ask("Admin email: ").strip()
    password = ask_secret(f"Password (at least {accounts.MIN_PASSWORD} characters, not shown): ")
    if ask_secret("The same password again: ") != password:
        print("The passwords don't match; nothing changed.", file=sys.stderr)
        return 1
    try:
        created = accounts.create_admin(store, email, password)
    except accounts.AccountError as error:
        print(f"{error} Nothing changed.", file=sys.stderr)
        return 1
    print(f"{'Created' if created else 'Updated'} the admin account {accounts.normalize_email(email)} in {where}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
