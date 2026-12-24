"""The marketplace must never show invented products, installs or ratings."""
import json
import os
import uuid

import pytest

from app.marketplace import store as mkt

_URL = os.getenv("STUDY_TEST_DATABASE_URL")


def _listing(item_id: str, author: str, **extra) -> dict:
    return {
        "id": item_id, "name": f"Item {item_id}", "type": "agent", "description": "x",
        "author": author, "version": "1.0.0", "pricing": "free", "price_usd": 0.0,
        "tags": [], "metadata": {}, "installs": 1420, "rating": 4.7, "rating_count": 38,
        "verified": True, "created_at": 1.0, "updated_at": 1.0, **extra,
    }


@pytest.fixture
def json_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(mkt, "WORKSPACES", tmp_path)
    monkeypatch.setattr(mkt, "_store", None)
    return tmp_path / ".marketplace"


async def test_new_marketplace_starts_empty(json_dir):
    await mkt.init_marketplace_store(None)
    assert await mkt.get_marketplace_store().list_items() == []


async def test_samples_are_hidden_and_user_listings_kept(json_dir):
    json_dir.mkdir()
    rows = [_listing(i, a) for i, a in mkt._SAMPLE_LISTINGS.items()]
    rows += [_listing("mine", "axiom-labs")]
    # Same id as a sample, but published by someone: must survive.
    rows[0] = _listing("listing-001", "axiom-labs", created_by=str(uuid.uuid4()))
    rows[1] = _listing("listing-002", "another-author")
    (json_dir / "listings.json").write_text(json.dumps({r["id"]: r for r in rows}))

    await mkt.init_marketplace_store(None)
    left = {i["id"] for i in await mkt.get_marketplace_store().list_items()}
    assert left == {"listing-001", "listing-002", "mine"}


@pytest.mark.skipif(not _URL, reason="needs STUDY_TEST_DATABASE_URL")
async def test_postgres_samples_are_soft_deleted_once():
    import asyncpg

    from app.core.db import init_db

    pool = await asyncpg.create_pool(_URL, min_size=1, max_size=2)
    try:
        async with pool.acquire() as conn:
            await init_db(conn)
        store = mkt.PgMarketplaceStore(pool)
        await store.init()
        for item_id, author in mkt._SAMPLE_LISTINGS.items():
            await store.upsert_item(_listing(item_id, author))

        assert await mkt.retire_sample_listings(store) == 4
        assert await mkt.retire_sample_listings(store) == 0
        visible = {i["id"] for i in await store.list_items()}
        assert not visible & set(mkt._SAMPLE_LISTINGS)
        async with pool.acquire() as conn:
            kept = await conn.fetchval(
                "SELECT COUNT(*) FROM marketplace_items WHERE id = ANY($1::text[]) AND deleted_at IS NOT NULL",
                list(mkt._SAMPLE_LISTINGS),
            )
        assert kept == 4  # recoverable, not erased
    finally:
        await pool.close()
