"""Unit tests for deterministic demo_shop seed generation and traps."""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from data.demo_shop.seed import generate_demo_shop_data


def test_seed_generation_is_deterministic() -> None:
    """Two runs with the same seed produce identical rows."""
    run_one = generate_demo_shop_data(num_orders=500, seed=42)
    run_two = generate_demo_shop_data(num_orders=500, seed=42)
    assert run_one == run_two


def test_seed_contains_all_section_7_1_traps() -> None:
    """Generated dataset includes all intentional messy-schema traps."""
    ds = generate_demo_shop_data(num_orders=1000, seed=42)

    assert len(ds.orders) == 1000
    assert len(ds.order_details) > len(ds.orders)

    # Region grouping in city_mst
    regions = {row[3] for row in ds.cities}
    assert regions == {"North", "South", "East", "West"}

    # Category hierarchy in cat_mst
    assert any(row[2] is None for row in ds.categories)
    assert any(row[2] is not None for row in ds.categories)

    # Duplicate customers + flg_act as Y/N/NULL
    name_phone_pairs = [(row[1], row[2]) for row in ds.customers]
    assert len(name_phone_pairs) > len(set(name_phone_pairs))
    flags = {row[5] for row in ds.customers}
    assert flags == {"Y", "N", None}

    # Soft deletes in prod_mst
    deleted_flags = {row[4] for row in ds.products}
    assert deleted_flags == {True, False}

    # Integer status codes including cancelled orders (status_cd == 4)
    status_codes = {row[3] for row in ds.orders}
    assert 3 in status_codes
    assert 4 in status_codes

    # Nullable and partial refunds
    assert any(row[2] is None and row[3] is None for row in ds.refunds)
    assert any(row[2] is not None for row in ds.refunds)

    # Multiple payments per order
    payment_order_ids = [row[1] for row in ds.payments]
    assert len(payment_order_ids) > len(set(payment_order_ids))
