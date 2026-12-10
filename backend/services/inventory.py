from __future__ import annotations

from typing import Any, Dict, List

from backend.models import ItemBundle, Warehouse


ITEM_KEYS = ("water", "food", "medicine", "blankets")


def available_stock(warehouse: Warehouse) -> Dict[str, int]:
    """Return unreserved stock quantities for a warehouse."""
    return {
        key: max(0, getattr(warehouse.stock, key) - getattr(warehouse.reserved, key))
        for key in ITEM_KEYS
    }


def can_fulfill(warehouse: Warehouse, items: ItemBundle) -> bool:
    """Check deterministically whether available stock covers the full order."""
    avail = available_stock(warehouse)
    return all(avail[key] >= getattr(items, key) for key in ITEM_KEYS)


def find_eligible_warehouses(
    warehouses: Dict[str, Warehouse],
    items: ItemBundle,
) -> List[Dict[str, Any]]:
    """Return summary dicts for warehouses that can fulfill the requested bundle."""
    eligible: List[Dict[str, Any]] = []
    for wh in warehouses.values():
        avail = available_stock(wh)
        if all(avail[key] >= getattr(items, key) for key in ITEM_KEYS):
            eligible.append(
                {
                    "warehouse_id": wh.id,
                    "name": wh.name,
                    "node_id": wh.node_id,
                    "available_stock": avail,
                }
            )
    return eligible


def reserve_stock(warehouse: Warehouse, items: ItemBundle) -> bool:
    """Deterministically reserve stock if available."""
    if not can_fulfill(warehouse, items):
        return False
    for key in ITEM_KEYS:
        setattr(
            warehouse.reserved,
            key,
            getattr(warehouse.reserved, key) + getattr(items, key),
        )
    return True


def release_stock(warehouse: Warehouse, items: ItemBundle) -> None:
    """Release previously reserved stock back to available pool."""
    for key in ITEM_KEYS:
        setattr(
            warehouse.reserved,
            key,
            max(0, getattr(warehouse.reserved, key) - getattr(items, key)),
        )


def commit_delivery(warehouse: Warehouse, items: ItemBundle) -> None:
    """Finalize stock deduction once a delivery reaches its relief camp."""
    for key in ITEM_KEYS:
        qty = getattr(items, key)
        setattr(warehouse.stock, key, max(0, getattr(warehouse.stock, key) - qty))
        setattr(warehouse.reserved, key, max(0, getattr(warehouse.reserved, key) - qty))
