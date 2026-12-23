from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from app.core.permissions import Actor, require_branch_access
from app.modules.inventory.schemas import (
    MAX_STOCK_QUANTITY, ExportReason, InventoryItem, InventoryMovement, MovementFilters,
    StockChangeResult, StockExportInput, StockImportInput, StockLineResult,
    MovementType, StocktakeInput,
)

LOW_STOCK_THRESHOLD = 5
AVAILABLE = "CAST(i.quantity AS SIGNED) - COALESCE(reservations.reserved, 0)"
OPEN_PREORDER_STATUSES = "'WAITING_STOCK', 'READY', 'NOTIFIED'"


def _escape_like(value: str) -> str:
    return value.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def list_inventory(
    db: Connection, store_id: int, branch_ids: list[int], *,
    variant_id: int | None = None, keyword: str | None = None,
    low_stock: bool = False, active_only: bool = False,
    limit: int = 50, offset: int = 0,
) -> list[InventoryItem]:
    if not branch_ids:
        return []

    term = (keyword or "").strip()
    tokens = [tok for tok in term.split() if tok][:5]

    where_clauses = ["i.branch_id IN :branches"]
    params: dict = {
        "store": store_id, "branches": branch_ids, "limit": limit, "offset": offset,
    }
    if variant_id is not None:
        where_clauses.append("i.variant_id = :variant")
        params["variant"] = variant_id
    if active_only:
        where_clauses.append("p.status = 'ACTIVE' AND v.status = 'ACTIVE'")
    if low_stock:
        where_clauses.append(f"({AVAILABLE}) < :threshold")
        params["threshold"] = LOW_STOCK_THRESHOLD

    for idx, tok in enumerate(tokens):
        key = f"tok_{idx}"
        params[key] = f"%{_escape_like(tok)}%"
        where_clauses.append(
            f"(v.sku LIKE :{key} ESCAPE '!' "
            f"OR v.barcode LIKE :{key} ESCAPE '!' "
            f"OR p.product_code LIKE :{key} ESCAPE '!' "
            f"OR p.name LIKE :{key} ESCAPE '!' "
            f"OR v.variant_name LIKE :{key} ESCAPE '!')"
        )

    if term:
        params["exact_term"] = term
        params["prefix_term"] = f"{_escape_like(term)}%"
        order_by = (
            "CASE "
            "WHEN v.sku = :exact_term OR v.barcode = :exact_term OR p.product_code = :exact_term THEN 0 "
            "WHEN v.sku LIKE :prefix_term ESCAPE '!' OR p.product_code LIKE :prefix_term ESCAPE '!' THEN 1 "
            "WHEN p.name LIKE :prefix_term ESCAPE '!' THEN 2 "
            "ELSE 3 END, "
            f"CASE WHEN ({AVAILABLE}) > 0 THEN 0 ELSE 1 END, "
            "p.name ASC, i.variant_id ASC"
        )
    elif active_only:
        order_by = f"CASE WHEN ({AVAILABLE}) > 0 THEN 0 ELSE 1 END, p.name ASC, i.variant_id ASC"
    else:
        order_by = "i.branch_id, i.variant_id"

    rows = db.execute(
        text(f"""
            SELECT b.branch_id AS branchId, b.name AS branchName,
                   p.product_id AS productId, p.name AS productName,
                   p.product_code AS productCode, p.image_url AS imageUrl,
                   v.variant_id AS variantId, v.variant_name AS variantName,
                   v.sku, v.barcode, v.price,
                   i.quantity, COALESCE(reservations.reserved, 0) AS reserved,
                   {AVAILABLE} AS available, i.updated_at AS updatedAt
            FROM inventory AS i
            JOIN branches AS b ON b.branch_id = i.branch_id AND b.store_id = :store
            JOIN product_variants AS v ON v.variant_id = i.variant_id
            JOIN products AS p ON p.product_id = v.product_id AND p.store_id = :store
            LEFT JOIN (
                SELECT po.branch_id, item.variant_id, SUM(item.allocated_quantity) AS reserved
                FROM preorders AS po
                JOIN preorder_items AS item ON item.preorder_id = po.preorder_id
                WHERE po.branch_id IN :branches
                  AND po.status IN ({OPEN_PREORDER_STATUSES})
                  {"AND item.variant_id = :variant" if variant_id is not None else ""}
                GROUP BY po.branch_id, item.variant_id
            ) AS reservations ON reservations.branch_id = i.branch_id
                             AND reservations.variant_id = i.variant_id
            WHERE {" AND ".join(where_clauses)}
            ORDER BY {order_by}
            LIMIT :limit OFFSET :offset
        """).bindparams(bindparam("branches", expanding=True)),
        params,
    ).mappings()
    return [InventoryItem.model_validate(row) for row in rows]


def list_inventory_movements(
    db: Connection, store_id: int, branch_ids: list[int], filters: MovementFilters,
) -> list[InventoryMovement]:
    if not branch_ids:
        return []

    end_operator = "<" if filters.end_exclusive else "<="
    conditions = ["i.branch_id IN :branches"]
    params = {
        "store": store_id, "branches": branch_ids, "limit": filters.size,
        "offset": (filters.page - 1) * filters.size,
    }
    for name, expression, value in (
        ("variant", "i.variant_id = :variant", filters.variantId),
        ("type", "m.movement_type = :type", filters.type),
        ("start", "m.created_at >= :start", filters.utc_bound(filters.from_date)),
        ("end", f"m.created_at {end_operator} :end", filters.utc_bound(filters.to_date, end=True)),
    ):
        if value is not None:
            conditions.append(expression)
            params[name] = value

    rows = db.execute(
        text(f"""
            SELECT m.movement_id AS movementId, i.inventory_id AS inventoryId,
                   b.branch_id AS branchId, b.name AS branchName,
                   p.product_id AS productId, p.name AS productName,
                   v.variant_id AS variantId, v.variant_name AS variantName, v.sku,
                   m.movement_type AS movementType, m.quantity_change AS quantityChange,
                   m.created_by AS createdBy, u.full_name AS createdByName, m.note,
                   m.reference_type AS referenceType, m.reference_id AS referenceId,
                   m.export_reason AS exportReason, m.created_at AS createdAt
            FROM inventory_movements AS m
            JOIN inventory AS i ON i.inventory_id = m.inventory_id
            JOIN branches AS b ON b.branch_id = i.branch_id AND b.store_id = :store
            JOIN product_variants AS v ON v.variant_id = i.variant_id
            JOIN products AS p ON p.product_id = v.product_id AND p.store_id = :store
            LEFT JOIN users AS u ON u.user_id = m.created_by AND u.store_id = :store
            WHERE {" AND ".join(conditions)}
            ORDER BY m.created_at DESC, m.movement_id DESC
            LIMIT :limit OFFSET :offset
        """).bindparams(bindparam("branches", expanding=True)),
        params,
    ).mappings()
    return [InventoryMovement.model_validate(row) for row in rows]


def check_variants(db: Connection, store_id: int, variant_ids: list[int]) -> None:
    found = db.execute(
        text("""
            SELECT v.variant_id
            FROM product_variants AS v
            JOIN products AS p ON p.product_id = v.product_id
            WHERE p.store_id = :store AND v.variant_id IN :variants
        """).bindparams(bindparam("variants", expanding=True)),
        {"store": store_id, "variants": variant_ids},
    ).scalars()
    missing = sorted(set(variant_ids) - set(found))
    if missing:
        raise HTTPException(404, {"code": "VARIANT_NOT_FOUND", "variantIds": missing})


def lock_inventory_rows(
    db: Connection, branch_id: int, variant_ids: list[int], *, create_missing: bool
) -> dict[int, tuple[int, int]]:
    rows = {}
    # Use the same ascending lock order for imports and exports.
    for variant_id in sorted(variant_ids):
        params = {"branch": branch_id, "variant": variant_id}
        if create_missing:
            db.execute(
                text("""
                    INSERT INTO inventory (branch_id, variant_id, quantity)
                    VALUES (:branch, :variant, 0)
                    ON DUPLICATE KEY UPDATE inventory_id = inventory_id
                """),
                params,
            )
        row = db.execute(
            text("""
                SELECT inventory_id, quantity FROM inventory
                WHERE branch_id = :branch AND variant_id = :variant
                FOR UPDATE
            """),
            params,
        ).one_or_none()
        if row is not None:
            rows[variant_id] = (row.inventory_id, row.quantity)
    return rows


def reserved_quantities(db: Connection, branch_id: int, variant_ids: list[int]) -> dict[int, int]:
    # Reservation writers must take the same inventory locks before changing allocations.
    rows = db.execute(
        text(f"""
            SELECT item.variant_id, SUM(item.allocated_quantity)
            FROM preorders AS po
            JOIN preorder_items AS item ON item.preorder_id = po.preorder_id
            WHERE po.branch_id = :branch AND po.status IN ({OPEN_PREORDER_STATUSES})
              AND item.variant_id IN :variants
            GROUP BY item.variant_id
        """).bindparams(bindparam("variants", expanding=True)),
        {"branch": branch_id, "variants": variant_ids},
    )
    return {variant_id: int(quantity) for variant_id, quantity in rows}


def check_export_stock(
    data: StockExportInput, rows: dict[int, tuple[int, int]], reserved_by_variant: dict[int, int]
) -> None:
    shortages = []
    for item in data.items:
        quantity = rows.get(item.variantId, (None, 0))[1]
        reserved = reserved_by_variant.get(item.variantId, 0)
        available = quantity - reserved
        if item.quantity > available:
            shortages.append({
                "variantId": item.variantId, "requested": item.quantity, "quantity": quantity,
                "reserved": reserved, "available": available,
            })
    if shortages:
        raise HTTPException(409, {"code": "INSUFFICIENT_STOCK", "items": shortages})


def record_movement(
    db: Connection, actor: Actor, *, variant_id: int, inventory_id: int,
    before: int, after: int, movement_type: MovementType, note: str | None,
    reason: ExportReason | None = None,
    reference_type: str | None = None, reference_id: int | None = None,
) -> StockLineResult:
    delta = after - before
    movement_id = None
    if delta:
        db.execute(
            text("UPDATE inventory SET quantity = :quantity WHERE inventory_id = :id"),
            {"quantity": after, "id": inventory_id},
        )
        movement_id = db.execute(
            text("""
                INSERT INTO inventory_movements
                    (inventory_id, movement_type, quantity_change, export_reason, note, created_by,
                     reference_type, reference_id)
                VALUES (:inventory, :type, :delta, :reason, :note, :user, :reference_type, :reference_id)
            """),
            {
                "inventory": inventory_id, "type": movement_type, "delta": delta,
                "reason": reason, "note": note, "user": actor.user_id,
                "reference_type": reference_type, "reference_id": reference_id,
            },
        ).lastrowid
    return StockLineResult(
        variantId=variant_id, inventoryId=inventory_id, movementId=movement_id,
        quantityBefore=before, quantityChange=delta, quantityAfter=after,
    )


def record_stocktake(
    db: Connection, actor: Actor, data: StocktakeInput, rows: dict[int, tuple[int, int]],
    reserved_by_variant: dict[int, int],
) -> StockChangeResult:
    shortages = []
    for item in data.items:
        reserved = reserved_by_variant.get(item.variantId, 0)
        if item.countedQuantity < reserved:
            shortages.append({
                "variantId": item.variantId, "countedQuantity": item.countedQuantity,
                "quantity": rows[item.variantId][1], "reserved": reserved,
            })
    if shortages:
        raise HTTPException(409, {"code": "STOCK_BELOW_RESERVED", "items": shortages})

    results = []
    for item in data.items:
        inventory_id, before = rows[item.variantId]
        results.append(record_movement(
            db, actor, variant_id=item.variantId, inventory_id=inventory_id, before=before,
            after=item.countedQuantity, movement_type="ADJUSTMENT", note=data.note,
        ))
    return StockChangeResult(branchId=data.branchId, movementType="ADJUSTMENT", items=results)


def change_stock(
    db: Connection, actor: Actor, data: StockImportInput | StocktakeInput,
    *, notes_by_variant: dict[int, str | None] | None = None,
    reference: tuple[str, int] | None = None,
) -> StockChangeResult:
    exporting = isinstance(data, StockExportInput)
    variant_ids = [item.variantId for item in data.items]
    require_branch_access(db, actor, data.branchId)
    check_variants(db, actor.store_id, variant_ids)
    rows = lock_inventory_rows(db, data.branchId, variant_ids, create_missing=not exporting)

    if isinstance(data, StocktakeInput):
        reserved = reserved_quantities(db, data.branchId, variant_ids)
        return record_stocktake(db, actor, data, rows, reserved)

    if isinstance(data, StockExportInput):
        check_export_stock(data, rows, reserved_quantities(db, data.branchId, variant_ids))
    movement_type = "EXPORT" if exporting else "IMPORT"
    reason = data.reason if isinstance(data, StockExportInput) else None
    results = []
    notes = notes_by_variant or {}
    for item in data.items:
        inventory_id, before = rows[item.variantId]
        delta = -item.quantity if exporting else item.quantity
        after = before + delta
        if after > MAX_STOCK_QUANTITY:
            raise HTTPException(409, {"code": "STOCK_LIMIT_EXCEEDED", "variantId": item.variantId})
        results.append(record_movement(
            db, actor, variant_id=item.variantId, inventory_id=inventory_id, before=before,
            after=after, movement_type=movement_type, reason=reason, note=notes.get(item.variantId, data.note),
            reference_type=reference[0] if reference else None,
            reference_id=reference[1] if reference else None,
        ))

    return StockChangeResult(branchId=data.branchId, movementType=movement_type, reason=reason, items=results)
