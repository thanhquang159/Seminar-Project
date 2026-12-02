"""Đề xuất thực đơn dùng chung hàng đợi POI, chỉ ghi dữ liệu chính thức khi duyệt."""

import hashlib
import json
from decimal import Decimal
from typing import Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import ghi_audit
from app.services.pg_identity import user_label


class MenuItemDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: UUID | None = None
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency_code: str = Field(default="VND", pattern=r"^[A-Z]{3}$")
    image_url: str | None = Field(default=None, max_length=2048)
    is_available: bool = True
    sort_order: int = Field(default=0, ge=0, le=2_147_483_647)


class MenuDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: UUID | None = None
    name: str = Field(default="Menu chính", min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    is_active: bool = True
    items: list[MenuItemDraft] = Field(default_factory=list, max_length=100)


class MenuChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: str = Field(pattern=r"^[a-f0-9]{64}$")
    menus: list[MenuDraft] = Field(max_length=20)

    @model_validator(mode="after")
    def unique_ids(self):
        menu_ids = [menu.id for menu in self.menus if menu.id is not None]
        item_ids = [item.id for menu in self.menus for item in menu.items if item.id is not None]
        if len(menu_ids) != len(set(menu_ids)) or len(item_ids) != len(set(item_ids)):
            raise ValueError("Không được lặp mã thực đơn hoặc mã món")
        return self


class MenuSnapshot(MenuChange):
    scope: Literal["menu"]
    name: str = Field(min_length=1, max_length=200)
    previous_menus: list[MenuDraft] = Field(max_length=20)


async def lock_owned_poi(db: AsyncSession, poi_id: UUID, owner_id: UUID) -> dict:
    row = (
        (
            await db.execute(
                text("""
        SELECT id, name, owner_id, publication_status FROM pois
        WHERE id = :poi_id AND owner_id = :owner_id FOR UPDATE
    """),
                {"poi_id": poi_id, "owner_id": owner_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy POI của bạn")
    if row["publication_status"] == "archived":
        raise HTTPException(status_code=409, detail="POI đã lưu trữ, không thể sửa thực đơn")
    return dict(row)


async def read_menus(db: AsyncSession, poi_id: UUID) -> list[MenuDraft]:
    rows = (
        (
            await db.execute(
                text("""
        SELECT m.id, m.name, m.description, m.is_active,
               COALESCE(jsonb_agg(jsonb_build_object(
                   'id', mi.id, 'name', mi.name, 'description', mi.description,
                   'price', mi.price, 'currency_code', mi.currency_code,
                   'image_url', mi.image_url, 'is_available', mi.is_available,
                   'sort_order', mi.sort_order
               ) ORDER BY mi.sort_order, mi.id) FILTER (WHERE mi.id IS NOT NULL),
               '[]'::jsonb) AS items
        FROM menus m LEFT JOIN menu_items mi ON mi.menu_id = m.id
        WHERE m.poi_id = :poi_id GROUP BY m.id ORDER BY m.id
    """),
                {"poi_id": poi_id},
            )
        )
        .mappings()
        .all()
    )
    return [MenuDraft.model_validate(dict(row)) for row in rows]


def menu_version(menus: list[MenuDraft]) -> str:
    # Giá 25000 và 25000.00 phải có cùng một phiên bản.
    data = [menu.model_dump(mode="json") for menu in menus]
    for menu in data:
        for item in menu["items"]:
            if item["price"] is not None:
                item["price"] = str(Decimal(item["price"]).quantize(Decimal("0.01")))
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def check_change(change: MenuChange, current: list[MenuDraft]) -> None:
    if change.base_version != menu_version(current):
        raise HTTPException(
            status_code=409, detail="Thực đơn đã thay đổi. Hãy tải lại và gửi đề xuất mới."
        )
    current_by_id = {menu.id: {item.id for item in menu.items} for menu in current}
    for menu in change.menus:
        if menu.id is not None and menu.id not in current_by_id:
            raise HTTPException(status_code=422, detail="Thực đơn không thuộc quán này")
        for item in menu.items:
            if item.id is not None and item.id not in current_by_id.get(menu.id, set()):
                raise HTTPException(status_code=422, detail="Món không thuộc thực đơn này")


async def approve_menu_change(
    db: AsyncSession, submission: dict, snapshot: dict, reviewer_id: UUID, user: dict
) -> dict:
    poi_id = submission["poi_id"]
    if poi_id is None:
        raise HTTPException(status_code=409, detail="Đề xuất thực đơn thiếu POI")
    poi_id = UUID(str(poi_id))
    owner_id = UUID(str(submission["owner_id"]))
    await lock_owned_poi(db, poi_id, owner_id)
    change = MenuSnapshot.model_validate(snapshot)
    check_change(change, await read_menus(db, poi_id))

    # Giữ mã hiện có, chỉ cấp mã cho thực đơn/món mới sau khi được duyệt.
    menu_ids, item_ids = [], []
    for menu in change.menus:
        menu_id = menu.id or uuid4()
        menu_ids.append(menu_id)
        await db.execute(
            text("""
            INSERT INTO menus (id, poi_id, name, description, is_active)
            VALUES (:id, :poi_id, :name, :description, :is_active)
            ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name,
                description = EXCLUDED.description, is_active = EXCLUDED.is_active,
                updated_at = now()
        """),
            {
                "id": menu_id,
                "poi_id": poi_id,
                "name": menu.name,
                "description": menu.description,
                "is_active": menu.is_active,
            },
        )
        for item in menu.items:
            item_id = item.id or uuid4()
            item_ids.append(item_id)
            await db.execute(
                text("""
                INSERT INTO menu_items (id, menu_id, name, description, price,
                    currency_code, image_url, is_available, sort_order)
                VALUES (:id, :menu_id, :name, :description, :price,
                    :currency_code, :image_url, :is_available, :sort_order)
                ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name,
                    description = EXCLUDED.description, price = EXCLUDED.price,
                    currency_code = EXCLUDED.currency_code, image_url = EXCLUDED.image_url,
                    is_available = EXCLUDED.is_available, sort_order = EXCLUDED.sort_order,
                    updated_at = now()
            """),
                {**item.model_dump(), "id": item_id, "menu_id": menu_id},
            )
    await db.execute(
        text("""
        DELETE FROM menu_items mi USING menus m WHERE mi.menu_id = m.id
        AND m.poi_id = :poi_id AND NOT (mi.id = ANY(CAST(:ids AS uuid[])))
    """),
        {"poi_id": poi_id, "ids": item_ids},
    )
    await db.execute(
        text("""
        DELETE FROM menus WHERE poi_id = :poi_id AND NOT (id = ANY(CAST(:ids AS uuid[])))
    """),
        {"poi_id": poi_id, "ids": menu_ids},
    )
    # Đổi mốc đồng bộ, giữ nguyên công khai, bản dịch và audio của POI.
    await db.execute(
        text("""
        UPDATE pois SET updated_at = now(), updated_by = :reviewer_id WHERE id = :poi_id
    """),
        {"poi_id": poi_id, "reviewer_id": reviewer_id},
    )
    await db.execute(
        text("""
        UPDATE poi_submissions SET status = 'approved', reviewed_by = :reviewer_id,
            reviewed_at = now(), updated_at = now() WHERE id = :submission_id
    """),
        {"submission_id": submission["id"], "reviewer_id": reviewer_id},
    )
    await db.execute(
        text("""
        INSERT INTO owner_notifications
            (owner_id, notification_type, title, message, reference_type, reference_id)
        VALUES (:owner_id, 'poi_submission_approved', 'Thực đơn đã được duyệt',
            :message, 'poi_submission', :submission_id)
    """),
        {
            "owner_id": owner_id,
            "submission_id": submission["id"],
            "message": f"Đề xuất thực đơn cho '{change.name}' đã được duyệt và áp dụng.",
        },
    )
    await ghi_audit(db, user_label(user), "poi:approve", f"submission:{submission['id']}")
    await db.commit()
    return {"ok": True, "poi_id": str(poi_id), "scope": "menu"}
