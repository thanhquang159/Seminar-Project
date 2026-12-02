"""Owner-scoped menu and menu-item management."""

import json
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import YeuCauOwnerDuyet
from app.postgres import get_db
from app.services.menu_review import (
    MenuChange,
    MenuSnapshot,
    check_change,
    lock_owned_poi,
    menu_version,
    read_menus,
)
from app.services.pg_identity import resolve_user_id

router = APIRouter(tags=["owner"])


class MenuCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(default="Menu chính", min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    is_active: bool = True


class MenuItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    image_url: str | None = Field(default=None, max_length=2048)
    is_available: bool = True
    sort_order: int = Field(default=0, ge=0, le=2_147_483_647)


class MenuItemUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    price: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    image_url: str | None = Field(default=None, max_length=2048)
    is_available: bool | None = None
    sort_order: int | None = Field(default=None, ge=0, le=2_147_483_647)


async def require_approved_owner(user: dict = YeuCauOwnerDuyet) -> dict:
    if user.get("role") != "poi_owner":
        raise HTTPException(status_code=403, detail="Chỉ chủ quán được quản lý menu")
    return user


YeuCauChuQuanDuyet = Depends(require_approved_owner)


def _parse_uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Id không đúng định dạng") from None


@router.get("/owner/pois/{poi_id}/menus", summary="Danh sách menu và món của tôi")
async def list_poi_menus(
    poi_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> list[dict]:
    owner_id = await resolve_user_id(db, user)
    poi_uuid = _parse_uuid(poi_id)
    result = await db.execute(
        text(
            """
            SELECT m.id::text AS id, m.poi_id::text AS poi_id,
                   m.name, m.description, m.is_active, m.created_at, m.updated_at,
                   COALESCE(
                       jsonb_agg(
                           jsonb_build_object(
                               'id', mi.id::text,
                               'menu_id', mi.menu_id::text,
                               'name', mi.name,
                               'description', mi.description,
                               'price', mi.price,
                               'currency_code', mi.currency_code,
                               'image_url', mi.image_url,
                               'is_available', mi.is_available,
                               'sort_order', mi.sort_order,
                               'created_at', mi.created_at,
                               'updated_at', mi.updated_at
                           ) ORDER BY mi.sort_order, mi.created_at
                       ) FILTER (WHERE mi.id IS NOT NULL),
                       '[]'::jsonb
                   ) AS items
            FROM menus AS m
            JOIN pois AS p ON p.id = m.poi_id
            LEFT JOIN menu_items AS mi ON mi.menu_id = m.id
            WHERE p.id = :poi_id AND p.owner_id = :owner_id
            GROUP BY m.id
            ORDER BY m.name, m.id
            """
        ),
        {"poi_id": poi_uuid, "owner_id": owner_id},
    )
    return [dict(row) for row in result.mappings().all()]


@router.post(
    "/owner/pois/{poi_id}/menus",
    status_code=201,
    summary="Đã ngừng: hãy gửi đề xuất thực đơn",
    deprecated=True,
)
async def create_poi_menu(
    poi_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    body: MenuCreate | None = None,
    user: dict = YeuCauChuQuanDuyet,
) -> dict:
    raise HTTPException(
        status_code=409,
        detail="Thay đổi thực đơn phải được Admin duyệt. Hãy gửi đề xuất tại /owner/pois/{poi_id}/menu-submissions.",
    )


@router.get("/owner/menus/{menu_id}/items", summary="Danh sách món trong menu của tôi")
async def list_menu_items(
    menu_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> list[dict]:
    owner_id = await resolve_user_id(db, user)
    menu_uuid = _parse_uuid(menu_id)
    result = await db.execute(
        text(
            """
            SELECT mi.id::text AS id, mi.menu_id::text AS menu_id,
                   mi.name, mi.description, mi.price, mi.currency_code,
                   mi.image_url, mi.is_available, mi.sort_order,
                   mi.created_at, mi.updated_at
            FROM menu_items AS mi
            JOIN menus AS m ON m.id = mi.menu_id
            JOIN pois AS p ON p.id = m.poi_id
            WHERE m.id = CAST(:menu_id AS uuid) AND p.owner_id = :owner_id
            ORDER BY mi.sort_order, mi.created_at, mi.id
            """
        ),
        {"menu_id": menu_uuid, "owner_id": owner_id},
    )
    return [dict(row) for row in result.mappings().all()]


@router.post(
    "/owner/menus/{menu_id}/items",
    status_code=201,
    summary="Đã ngừng: hãy gửi đề xuất thực đơn",
    deprecated=True,
)
async def create_menu_item(
    menu_id: str,
    body: MenuItemCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> dict:
    raise HTTPException(
        status_code=409,
        detail="Thay đổi thực đơn phải được Admin duyệt. Hãy gửi đề xuất tại /owner/pois/{poi_id}/menu-submissions.",
    )


@router.put(
    "/owner/menus/{menu_id}/items/{item_id}",
    summary="Đã ngừng: hãy gửi đề xuất thực đơn",
    deprecated=True,
)
async def update_menu_item(
    menu_id: str,
    item_id: str,
    body: MenuItemUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> dict:
    raise HTTPException(
        status_code=409,
        detail="Thay đổi thực đơn phải được Admin duyệt. Hãy gửi đề xuất tại /owner/pois/{poi_id}/menu-submissions.",
    )


@router.delete(
    "/owner/menus/{menu_id}/items/{item_id}",
    summary="Đã ngừng: hãy gửi đề xuất thực đơn",
    deprecated=True,
)
async def delete_menu_item(
    menu_id: str,
    item_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> dict:
    raise HTTPException(
        status_code=409,
        detail="Thay đổi thực đơn phải được Admin duyệt. Hãy gửi đề xuất tại /owner/pois/{poi_id}/menu-submissions.",
    )


@router.get("/owner/pois/{poi_id}/menu-draft", summary="Đọc thực đơn đã duyệt để lập đề xuất")
async def get_menu_draft(
    poi_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> dict:
    owner_id = await resolve_user_id(db, user)
    poi_uuid = _parse_uuid(poi_id)
    await lock_owned_poi(db, poi_uuid, owner_id)
    menus = await read_menus(db, poi_uuid)
    return {
        "base_version": menu_version(menus),
        "menus": [menu.model_dump(mode="json") for menu in menus],
    }


@router.post(
    "/owner/pois/{poi_id}/menu-submissions",
    status_code=201,
    summary="Gửi đề xuất thay đổi thực đơn chờ Admin duyệt",
)
async def submit_menu_change(
    poi_id: str,
    body: MenuChange,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauChuQuanDuyet,
) -> dict:
    owner_id = await resolve_user_id(db, user)
    poi_uuid = _parse_uuid(poi_id)
    poi = await lock_owned_poi(db, poi_uuid, owner_id)
    current = await read_menus(db, poi_uuid)
    check_change(body, current)
    if menu_version(body.menus) == menu_version(current):
        raise HTTPException(status_code=422, detail="Thực đơn chưa có thay đổi")
    pending = await db.execute(
        text("""
        SELECT id FROM poi_submissions WHERE poi_id = :poi_id AND status = 'pending'
        AND content_snapshot ->> 'scope' = 'menu' LIMIT 1
    """),
        {"poi_id": poi_uuid},
    )
    if pending.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=409, detail="Đã có đề xuất thực đơn chờ duyệt. Hãy chờ Admin xử lý."
        )
    snapshot = MenuSnapshot(
        **body.model_dump(), scope="menu", name=poi["name"], previous_menus=current
    )
    result = await db.execute(
        text("""
        INSERT INTO poi_submissions (owner_id, poi_id, submission_type, content_snapshot, status)
        VALUES (:owner_id, :poi_id, 'update', CAST(:snapshot AS jsonb), 'pending') RETURNING id
    """),
        {
            "owner_id": owner_id,
            "poi_id": poi_uuid,
            "snapshot": json.dumps(snapshot.model_dump(mode="json")),
        },
    )
    submission_id = result.scalar_one()
    await db.commit()
    return {"ok": True, "submission_id": str(submission_id), "status": "pending"}
