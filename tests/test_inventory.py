"""Inventory Agent services: stock availability, reservation and delivery accounting."""
from __future__ import annotations

from backend.models import ItemBundle
from backend.services.inventory import (
    available_stock,
    can_fulfill,
    commit_delivery,
    find_eligible_warehouses,
    release_stock,
    reserve_stock,
)


def _warehouse(world):
    return next(iter(world.warehouses.values()))


def test_reserve_and_release_round_trip(fresh_world):
    wh = _warehouse(fresh_world)
    before = available_stock(wh)
    items = ItemBundle(water=10, food=5, medicine=2, blankets=1)
    assert reserve_stock(wh, items)
    after = available_stock(wh)
    assert after["water"] == before["water"] - 10
    release_stock(wh, items)
    assert available_stock(wh) == before


def test_cannot_reserve_more_than_available(fresh_world):
    wh = _warehouse(fresh_world)
    too_much = ItemBundle(water=wh.stock.water + 1)
    assert not can_fulfill(wh, too_much)
    assert not reserve_stock(wh, too_much)


def test_commit_delivery_reduces_stock_and_reservation(fresh_world):
    wh = _warehouse(fresh_world)
    items = ItemBundle(water=7)
    start = wh.stock.water
    reserve_stock(wh, items)
    commit_delivery(wh, items)
    assert wh.stock.water == start - 7
    assert wh.reserved.water == 0


def test_eligible_warehouses_filter(fresh_world):
    assert len(find_eligible_warehouses(fresh_world.warehouses, ItemBundle(water=1))) == len(fresh_world.warehouses)
    assert find_eligible_warehouses(fresh_world.warehouses, ItemBundle(water=10**9)) == []


def test_item_bundle_helpers():
    bundle = ItemBundle(water=1, food=2, medicine=3, blankets=4)
    assert bundle.total_units() == 10
    assert bundle.to_dict() == {"water": 1, "food": 2, "medicine": 3, "blankets": 4}
