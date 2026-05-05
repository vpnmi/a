"""Manually trigger identity refresh for all active accounts."""
import asyncio
import os
import sys
import sqlite3

sys.path.insert(0, "/app")
os.environ.setdefault("ACCOUNT_STORAGE", "local")
os.environ.setdefault("ACCOUNT_LOCAL_PATH", "data/accounts.db")

async def main():
    from app.control.account.backends.factory import create_repository
    repo = create_repository()
    await repo.initialize()
    from app.control.account.refresh import AccountRefreshService
    svc = AccountRefreshService(repo)

    from app.control.account.commands import ListAccountsQuery
    page = await repo.list_accounts(ListAccountsQuery())
    tokens = [r.token for r in page.items if not r.is_deleted()]
    print(f"Active tokens: {len(tokens)}")

    for t in tokens:
        print(f"\nRefreshing token: {t[:30]}...")
        try:
            result = await svc.refresh_tokens([t])
            print(f"  Result: checked={result.checked} refreshed={result.refreshed} failed={result.failed}")
        except Exception as e:
            print(f"  Error: {e}")

    conn = sqlite3.connect("/app/data/accounts.db")
    for row in conn.execute("SELECT token, ext FROM accounts WHERE deleted_at IS NULL"):
        print(f"\nToken: {row[0][:30]}...")
        print(f"  EXT: {row[1]}")
    conn.close()

asyncio.run(main())
