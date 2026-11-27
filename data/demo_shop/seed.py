"""Deterministic, idempotent Faker seed script for the demo_shop database."""

from __future__ import annotations

import argparse
import os
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from faker import Faker

DEFAULT_SEED = 42
DEFAULT_ORDERS = 50_000
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


@dataclass(frozen=True)
class DemoShopDataset:
    """Container for deterministically generated demo_shop table rows."""

    cities: list[tuple[str, str, str, str]]
    categories: list[tuple[int, str, int | None]]
    customers: list[tuple[int, str, str, date, str, str | None]]
    products: list[tuple[int, str, int, Decimal, bool]]
    orders: list[tuple[int, int, datetime, int, Decimal, Decimal, Decimal]]
    order_details: list[tuple[int, int, int, int, Decimal]]
    refunds: list[tuple[int, int, Decimal | None, datetime | None]]
    payments: list[tuple[int, int, str, Decimal, datetime]]


def _build_cities() -> list[tuple[str, str, str, str]]:
    """Return fixed city master rows across four regions."""
    return [
        ("DEL", "New Delhi", "Delhi", "North"),
        ("GGN", "Gurugram", "Haryana", "North"),
        ("JAI", "Jaipur", "Rajasthan", "North"),
        ("LKO", "Lucknow", "Uttar Pradesh", "North"),
        ("BLR", "Bengaluru", "Karnataka", "South"),
        ("HYD", "Hyderabad", "Telangana", "South"),
        ("CHE", "Chennai", "Tamil Nadu", "South"),
        ("KOC", "Kochi", "Kerala", "South"),
        ("MUM", "Mumbai", "Maharashtra", "West"),
        ("PUN", "Pune", "Maharashtra", "West"),
        ("AMD", "Ahmedabad", "Gujarat", "West"),
        ("SUR", "Surat", "Gujarat", "West"),
        ("KOL", "Kolkata", "West Bengal", "East"),
        ("BBI", "Bhubaneswar", "Odisha", "East"),
        ("PAT", "Patna", "Bihar", "East"),
        ("GHY", "Guwahati", "Assam", "East"),
    ]


def _build_categories() -> list[tuple[int, str, int | None]]:
    """Return a two-level category hierarchy."""
    top_categories = [
        (1, "Electronics", None),
        (2, "Home & Kitchen", None),
        (3, "Apparel", None),
        (4, "Books & Media", None),
        (5, "Sports & Fitness", None),
    ]
    sub_categories = [
        (101, "Smartphones", 1),
        (102, "Laptops", 1),
        (103, "Audio", 1),
        (201, "Cookware", 2),
        (202, "Appliances", 2),
        (203, "Furniture", 2),
        (301, "Menswear", 3),
        (302, "Womenswear", 3),
        (303, "Footwear", 3),
        (401, "Fiction", 4),
        (402, "Technical Books", 4),
        (403, "Stationery", 4),
        (501, "Gym Equipment", 5),
        (502, "Outdoor Gear", 5),
        (503, "Activewear", 5),
    ]
    return top_categories + sub_categories


def _build_customers(
    fake: Faker, rng: random.Random, num_customers: int, city_codes: list[str]
) -> list[tuple[int, str, str, date, str, str | None]]:
    """Generate customers with intentional duplicates and Y/N/NULL flg_act."""
    customers: list[tuple[int, str, str, date, str, str | None]] = []
    start_date = date(2022, 1, 1)

    for cust_id in range(1, num_customers + 1):
        if cust_id > 20 and rng.random() < 0.05:
            # Duplicate customer trap: reuse name and phone from an earlier customer.
            orig = customers[rng.randrange(0, len(customers))]
            nm, ph = orig[1], orig[2]
        else:
            nm = fake.name()
            ph = fake.numerify("9#########")

        reg_dt = start_date + timedelta(days=rng.randint(0, 900))
        city_cd = rng.choice(city_codes)
        flag_roll = rng.random()
        if flag_roll < 0.75:
            flg_act: str | None = "Y"
        elif flag_roll < 0.90:
            flg_act = "N"
        else:
            flg_act = None

        customers.append((cust_id, nm, ph, reg_dt, city_cd, flg_act))
    return customers


def _build_products(
    fake: Faker, rng: random.Random, num_products: int, leaf_cat_ids: list[int]
) -> list[tuple[int, str, int, Decimal, bool]]:
    """Generate products including ~12% soft-deleted rows."""
    products: list[tuple[int, str, int, Decimal, bool]] = []
    for prod_id in range(1, num_products + 1):
        prod_nm = f"{fake.word().title()} {fake.word().title()} {prod_id}"
        cat_id = rng.choice(leaf_cat_ids)
        cost_prc = Decimal(f"{rng.uniform(15.0, 800.0):.2f}")
        is_del = (prod_id % 9 == 0) or (rng.random() < 0.05)
        products.append((prod_id, prod_nm, cat_id, cost_prc, is_del))
    return products


def generate_demo_shop_data(
    num_orders: int = DEFAULT_ORDERS, seed: int = DEFAULT_SEED
) -> DemoShopDataset:
    """Deterministically generate all demo_shop tables with intentional traps."""
    Faker.seed(seed)
    fake = Faker("en_IN")
    fake.seed_instance(seed)
    rng = random.Random(seed)

    cities = _build_cities()
    city_codes = [c[0] for c in cities]
    categories = _build_categories()
    leaf_cat_ids = [c[0] for c in categories if c[2] is not None]

    num_customers = max(50, num_orders // 10)
    num_products = max(25, num_orders // 250)

    customers = _build_customers(fake, rng, num_customers, city_codes)
    products = _build_products(fake, rng, num_products, leaf_cat_ids)

    orders: list[tuple[int, int, datetime, int, Decimal, Decimal, Decimal]] = []
    order_details: list[tuple[int, int, int, int, Decimal]] = []
    refunds: list[tuple[int, int, Decimal | None, datetime | None]] = []
    payments: list[tuple[int, int, str, Decimal, datetime]] = []

    base_dt = datetime(2024, 1, 1, 8, 0, 0)
    status_choices = [1, 2, 3, 4, 5]
    status_weights = [0.05, 0.05, 0.72, 0.12, 0.06]
    payment_modes = ["CARD", "UPI", "WALLET", "NETBANKING"]

    dtl_id = 1
    rf_id = 1
    pay_id = 1

    for ord_id in range(1, num_orders + 1):
        cust_id = rng.randint(1, num_customers)
        ord_dt = base_dt + timedelta(
            days=rng.randint(0, 540),
            seconds=rng.randint(0, 86399),
        )
        status_cd = rng.choices(status_choices, weights=status_weights, k=1)[0]

        line_count = rng.choices([1, 2, 3, 4], weights=[0.45, 0.30, 0.15, 0.10], k=1)[0]
        tot_amt = Decimal("0.00")
        for _ in range(line_count):
            prod = products[rng.randrange(0, num_products)]
            prod_id = prod[0]
            qty = rng.randint(1, 4)
            unit_prc = (prod[3] * Decimal("1.25")).quantize(Decimal("0.01"))
            order_details.append((dtl_id, ord_id, prod_id, qty, unit_prc))
            tot_amt += unit_prc * qty
            dtl_id += 1

        disc_amt = (
            (tot_amt * Decimal(f"{rng.uniform(0.05, 0.20):.2f}")).quantize(Decimal("0.01"))
            if rng.random() < 0.30
            else Decimal("0.00")
        )
        ship_amt = Decimal("0.00") if tot_amt >= Decimal("500.00") else Decimal("49.00")
        orders.append((ord_id, cust_id, ord_dt, status_cd, tot_amt, disc_amt, ship_amt))

        # Refunds trap: partial and nullable refunds on a subset of completed/returned orders.
        if status_cd == 5 or (status_cd == 3 and rng.random() < 0.05):
            if rng.random() < 0.15:
                rf_amt: Decimal | None = None
                rf_dt: datetime | None = None
            else:
                ratio = Decimal("1.00") if rng.random() < 0.50 else Decimal("0.50")
                rf_amt = (tot_amt * ratio).quantize(Decimal("0.01"))
                rf_dt = ord_dt + timedelta(days=rng.randint(1, 14))
            refunds.append((rf_id, ord_id, rf_amt, rf_dt))
            rf_id += 1

        # Multiple payments trap: ~20% of non-cancelled orders split across two payment rows.
        if status_cd != 4:
            net_payable = tot_amt - disc_amt + ship_amt
            if rng.random() < 0.20 and net_payable > Decimal("10.00"):
                first_part = (net_payable * Decimal("0.60")).quantize(Decimal("0.01"))
                second_part = net_payable - first_part
                payments.append(
                    (pay_id, ord_id, rng.choice(payment_modes), first_part, ord_dt)
                )
                pay_id += 1
                payments.append(
                    (
                        pay_id,
                        ord_id,
                        rng.choice(payment_modes),
                        second_part,
                        ord_dt + timedelta(minutes=2),
                    )
                )
                pay_id += 1
            else:
                payments.append(
                    (pay_id, ord_id, rng.choice(payment_modes), net_payable, ord_dt)
                )
                pay_id += 1

    return DemoShopDataset(
        cities=cities,
        categories=categories,
        customers=customers,
        products=products,
        orders=orders,
        order_details=order_details,
        refunds=refunds,
        payments=payments,
    )


def _copy_rows(
    cur: psycopg.Cursor[Any], table: str, columns: list[str], rows: list[tuple[Any, ...]]
) -> None:
    """Bulk load rows into a table using PostgreSQL COPY."""
    col_list = ", ".join(columns)
    with cur.copy(f"COPY {table} ({col_list}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)


def seed_database(
    dsn: str, num_orders: int = DEFAULT_ORDERS, reset: bool = False
) -> dict[str, int]:
    """Create schema if needed and deterministically seed demo_shop."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")

    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            cur.execute("SELECT COUNT(*) FROM ord_hdr")
            existing_orders = int(cur.fetchone()[0])

            if existing_orders > 0 and not reset:
                return {"status": 0, "existing_orders": existing_orders}

            if reset:
                cur.execute(
                    "TRUNCATE TABLE pay_txn, refund_txn, ord_dtl, ord_hdr, "
                    "prod_mst, cust_mst, cat_mst, city_mst RESTART IDENTITY CASCADE"
                )

            dataset = generate_demo_shop_data(num_orders=num_orders, seed=DEFAULT_SEED)
            _copy_rows(
                cur,
                "city_mst",
                ["city_cd", "city_nm", "state_nm", "region"],
                dataset.cities,
            )
            _copy_rows(
                cur,
                "cat_mst",
                ["cat_id", "cat_nm", "parent_cat_id"],
                dataset.categories,
            )
            _copy_rows(
                cur,
                "cust_mst",
                ["cust_id", "nm", "ph", "reg_dt", "city_cd", "flg_act"],
                dataset.customers,
            )
            _copy_rows(
                cur,
                "prod_mst",
                ["prod_id", "prod_nm", "cat_id", "cost_prc", "is_del"],
                dataset.products,
            )
            _copy_rows(
                cur,
                "ord_hdr",
                [
                    "ord_id",
                    "cust_id",
                    "ord_dt",
                    "status_cd",
                    "tot_amt",
                    "disc_amt",
                    "ship_amt",
                ],
                dataset.orders,
            )
            _copy_rows(
                cur,
                "ord_dtl",
                ["dtl_id", "ord_id", "prod_id", "qty", "unit_prc"],
                dataset.order_details,
            )
            _copy_rows(
                cur,
                "refund_txn",
                ["rf_id", "ord_id", "rf_amt", "rf_dt"],
                dataset.refunds,
            )
            _copy_rows(
                cur,
                "pay_txn",
                ["pay_id", "ord_id", "mode_cd", "pay_amt", "pay_dt"],
                dataset.payments,
            )
        conn.commit()

    return {
        "cities": len(dataset.cities),
        "categories": len(dataset.categories),
        "customers": len(dataset.customers),
        "products": len(dataset.products),
        "orders": len(dataset.orders),
        "order_details": len(dataset.order_details),
        "refunds": len(dataset.refunds),
        "payments": len(dataset.payments),
    }


def main() -> None:
    """CLI entry point for seeding demo_shop."""
    parser = argparse.ArgumentParser(description="Seed the demo_shop PostgreSQL database.")
    parser.add_argument(
        "--dsn",
        default=os.getenv(
            "DEMO_ADMIN_DB_URL",
            "postgresql://demo_admin:demo_admin_dev@localhost:5433/demo_shop",
        ),
        help="Admin PostgreSQL connection string for demo_shop.",
    )
    parser.add_argument(
        "--orders",
        type=int,
        default=DEFAULT_ORDERS,
        help="Number of orders to generate (default: 50000).",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Truncate existing tables before seeding.",
    )
    args = parser.parse_args()

    result = seed_database(dsn=args.dsn, num_orders=args.orders, reset=args.reset)
    if "existing_orders" in result:
        print(
            f"demo_shop already seeded with {result['existing_orders']} orders; skipping."
        )
    else:
        print(f"Seeded demo_shop successfully: {result}")


if __name__ == "__main__":
    main()
