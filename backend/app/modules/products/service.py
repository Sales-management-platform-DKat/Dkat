from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from app.modules.products.category_service import get_category, lock_store
from app.modules.products.catalog_transaction import CatalogConflict, CatalogNotFound
from app.modules.products.codes import generate_product_code
from app.modules.products.schemas import (
    Product, ProductCreate, ProductDetail, ProductInput, ProductRecord, ProductSort,
    ProductStatus, ProductVariant,
)
from app.modules.products.variant_service import list_variant_details, save_variant
from app.modules.products.variant_schemas import ProductFullInput, VariantInput

PRODUCT_INNER_ORDER = {
    "id": "p.product_id ASC",
    "-id": "p.product_id DESC",
    "name": "p.name ASC, p.product_id ASC",
    "-name": "p.name DESC, p.product_id ASC",
    "createdAt": "p.created_at ASC, p.product_id ASC",
    "-createdAt": "p.created_at DESC, p.product_id ASC",
    "price": "COALESCE(vp.min_price, 999999999999) ASC, p.product_id ASC",
    "-price": "COALESCE(vp.min_price, -1) DESC, p.product_id ASC",
}

PRODUCT_ORDER = {
    "id": "p.product_id ASC",
    "-id": "p.product_id DESC",
    "name": "p.name ASC, p.product_id ASC",
    "-name": "p.name DESC, p.product_id ASC",
    "createdAt": "p.created_at ASC, p.product_id ASC",
    "-createdAt": "p.created_at DESC, p.product_id ASC",
    "price": "COALESCE(p.min_price, 999999999999) ASC, p.product_id ASC",
    "-price": "COALESCE(p.min_price, -1) DESC, p.product_id ASC",
}


def list_products(
    connection: Connection, store_id: int, limit: int, offset: int, *,
    keyword: str | None = None, category_id: int | None = None,
    status: ProductStatus = "ACTIVE", sort: ProductSort = "id",
) -> list[Product]:
    term = (keyword or "").strip()
    tokens = [tok for tok in term.split() if tok][:5]
    inner_order = PRODUCT_INNER_ORDER[sort]
    order = PRODUCT_ORDER[sort]

    where_clauses = ["p.store_id = :store_id", "p.status = :status"]
    params: dict = {
        "store_id": store_id, "limit": limit, "offset": offset, "status": status,
    }
    if category_id is not None:
        where_clauses.append("p.category_id = :category_id")
        params["category_id"] = category_id

    for idx, tok in enumerate(tokens):
        key = f"tok_{idx}"
        escaped = tok.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        params[key] = f"%{escaped}%"
        where_clauses.append(
            f"(p.name LIKE :{key} ESCAPE '!' "
            f"OR p.product_code LIKE :{key} ESCAPE '!' "
            f"OR EXISTS (SELECT 1 FROM product_variants AS matched "
            f"WHERE matched.product_id = p.product_id "
            f"AND (matched.sku LIKE :{key} ESCAPE '!' "
            f"OR matched.barcode LIKE :{key} ESCAPE '!' "
            f"OR matched.variant_name LIKE :{key} ESCAPE '!')))"
        )

    rows = connection.execute(
        text(f"""
            SELECT p.product_id, p.category_id, p.product_code, p.name, p.image_url,
                   v.variant_id, v.sku, v.variant_name, v.price
            FROM (
                SELECT p.product_id, p.category_id, p.product_code, p.name, p.image_url, p.created_at,
                       vp.min_price
                FROM products AS p
                LEFT JOIN (
                    SELECT product_id, MIN(price) AS min_price
                    FROM product_variants
                    WHERE status = 'ACTIVE'
                    GROUP BY product_id
                ) AS vp ON vp.product_id = p.product_id
                WHERE {" AND ".join(where_clauses)}
                ORDER BY {inner_order}
                LIMIT :limit OFFSET :offset
            ) AS p
            LEFT JOIN product_variants AS v
                ON v.product_id = p.product_id AND v.status = 'ACTIVE'
            ORDER BY {order}, v.variant_id
        """),
        params,
    ).mappings()

    products: dict[int, Product] = {}
    for row in rows:
        product = products.get(row["product_id"])
        if product is None:
            product = Product(
                product_id=row["product_id"],
                category_id=row["category_id"],
                product_code=row["product_code"],
                name=row["name"],
                image_url=row["image_url"],
                variants=[],
            )
            products[product.product_id] = product
        if row["variant_id"] is not None:
            product.variants.append(ProductVariant.model_validate(row))
    return list(products.values())


def require_active_category(db: Connection, store_id: int, category_id: int) -> str:
    category = get_category(db, store_id, category_id)
    if category.status != "ACTIVE":
        raise CatalogConflict("Product category is inactive")
    return category.name


def get_product_record(db: Connection, store_id: int, product_id: int) -> ProductRecord:
    row = db.execute(
        text("""
            SELECT product_id AS productId, category_id AS categoryId,
                   product_code AS productCode, name, description, image_url AS imageUrl,
                   status, created_by AS createdBy
            FROM products WHERE store_id = :store AND product_id = :id
        """),
        {"store": store_id, "id": product_id},
    ).mappings().one_or_none()
    if row is None:
        raise CatalogNotFound("Product not found")
    return ProductRecord.model_validate(row)


def get_product_detail(db: Connection, store_id: int, product_id: int) -> ProductDetail:
    product = get_product_record(db, store_id, product_id)
    return ProductDetail(**product.model_dump(), variants=list_variant_details(db, store_id, product_id))


def create_product(db: Connection, store_id: int, user_id: int, data: ProductCreate) -> ProductRecord:
    lock_store(db, store_id)
    category_name = require_active_category(db, store_id, data.categoryId)
    code = data.productCode or generate_product_code(db, store_id, category_name)
    try:
        result = db.execute(
            text("""
                INSERT INTO products
                    (store_id, category_id, product_code, name, description, image_url, status, created_by)
                VALUES (:store, :categoryId, :productCode, :name, :description, :imageUrl, 'ACTIVE', :user)
            """),
            {**data.model_dump(), "productCode": code, "store": store_id, "user": user_id},
        )
    except IntegrityError as error:
        if getattr(error.orig, "args", ())[:1] == (1062,):
            raise CatalogConflict("Product code already exists in this store") from error
        raise
    return get_product_record(db, store_id, result.lastrowid)


def update_product(db: Connection, store_id: int, product_id: int, data: ProductInput) -> ProductRecord:
    lock_store(db, store_id)
    current = get_product_record(db, store_id, product_id)
    category = get_category(db, store_id, data.categoryId)
    if current.status == "ACTIVE" and category.status != "ACTIVE":
        raise CatalogConflict("Product category is inactive")
    db.execute(
        text("""
            UPDATE products SET category_id = :categoryId, name = :name,
                                description = :description, image_url = :imageUrl
            WHERE store_id = :store AND product_id = :id
        """),
        {**data.model_dump(), "store": store_id, "id": product_id},
    )
    return get_product_record(db, store_id, product_id)


def change_product_status(
    db: Connection, store_id: int, product_id: int, status: ProductStatus
) -> ProductRecord:
    lock_store(db, store_id)
    current = get_product_record(db, store_id, product_id)
    if status == "ACTIVE":
        require_active_category(db, store_id, current.categoryId)
    db.execute(
        text("UPDATE products SET status = :status WHERE store_id = :store AND product_id = :id"),
        {"store": store_id, "id": product_id, "status": status},
    )
    return get_product_record(db, store_id, product_id)


def create_product_with_variants(db: Connection, actor, data: ProductFullInput) -> ProductDetail:
    # Imported here to avoid a module cycle (inventory imports product schemas).
    from app.core.permissions import require_branch_access
    from app.modules.inventory.schemas import StockImportInput, StockLineInput
    from app.modules.inventory.service import change_stock

    record = create_product(db, actor.store_id, actor.user_id, ProductCreate(
        categoryId=data.categoryId, name=data.name, productCode=data.productCode,
        description=data.description, imageUrl=data.imageUrl,
    ))
    opening = []
    for variant in data.variants:
        fields = variant.model_dump(exclude={"initialQuantity"})
        if actor.role != "OWNER":
            fields["costPrice"] = None
        saved = save_variant(db, actor.store_id, VariantInput(**fields), product_id=record.productId)
        if variant.initialQuantity:
            opening.append(StockLineInput(variantId=saved.variant_id, quantity=variant.initialQuantity))
    if opening:
        if actor.role == "EMPLOYEE":
            raise HTTPException(403, "Bạn không có quyền thay đổi tồn kho.")
        require_branch_access(db, actor, data.stockBranchId)
        change_stock(db, actor, StockImportInput(
            branchId=data.stockBranchId, items=opening, note="Tồn đầu kỳ khi tạo sản phẩm",
        ))
    return get_product_detail(db, actor.store_id, record.productId)
