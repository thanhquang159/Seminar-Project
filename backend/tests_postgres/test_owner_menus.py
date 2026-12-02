import asyncio
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app import auth
from app.postgres import get_db
from app.routers import owner_menus


class FakeResult:
    def __init__(self, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._scalar


class FakeSession:
    def __init__(self, *results):
        self.results = list(results)
        self.statements = []
        self.committed = False

    async def execute(self, statement, params=None):
        self.statements.append((str(statement), params or {}))
        if self.results:
            return self.results.pop(0)
        return FakeResult()

    async def commit(self):
        self.committed = True


def _item_row(item_id, menu_id):
    return {
        "id": str(item_id),
        "menu_id": str(menu_id),
        "name": "Bánh mì",
        "description": "Bánh mì thịt",
        "price": Decimal("25000.00"),
        "currency_code": "VND",
        "image_url": "https://example.test/banh-mi.jpg",
        "is_available": True,
        "sort_order": 0,
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }


def test_menu_listing_returns_only_the_owned_poi_menus_with_items():
    owner_id = uuid4()
    poi_id = uuid4()
    session = FakeSession(
        FakeResult(
            [
                {
                    "id": str(uuid4()),
                    "poi_id": str(uuid4()),
                    "name": "Món chính",
                    "description": None,
                    "is_active": True,
                    "created_at": None,
                    "updated_at": None,
                    "items": [_item_row(uuid4(), uuid4())],
                }
            ]
        )
    )

    menus = asyncio.run(
        owner_menus.list_poi_menus(
            str(poi_id),
            session,
            {"id": str(owner_id), "role": "poi_owner"},
        )
    )

    sql, params = session.statements[0]
    assert len(menus) == 1
    assert menus[0]["items"][0]["name"] == "Bánh mì"
    assert "JOIN pois AS p ON p.id = m.poi_id" in sql
    assert "WHERE p.id = :poi_id AND p.owner_id = :owner_id" in sql
    assert "ORDER BY m.name, m.id" in sql
    assert "ORDER BY p.name" not in sql
    assert params == {"poi_id": poi_id, "owner_id": owner_id}


def test_menu_item_input_rejects_arbitrary_owner_id():
    with pytest.raises(ValidationError):
        owner_menus.MenuItemCreate(name="Bánh mì", owner_id=str(uuid4()))


def test_menu_routes_require_owner_role():
    with pytest.raises(HTTPException) as error:
        asyncio.run(owner_menus.require_approved_owner({"role": "admin"}))
    assert error.value.status_code == 403


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", "/owner/pois/{id}/menus", {}),
        ("POST", "/owner/menus/{id}/items", {"name": "Bánh mì"}),
        ("PUT", "/owner/menus/{id}/items/{id}", {"price": 30000}),
        ("DELETE", "/owner/menus/{id}/items/{id}", None),
    ],
)
def test_direct_writes_require_review(method, path, body):
    session = FakeSession()
    app = FastAPI()
    app.include_router(owner_menus.router)
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[auth.doi_owner_da_duyet] = lambda: {"role": "poi_owner"}

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.request(method, path.format(id=uuid4()), json=body)
            assert response.status_code == 409
            assert "Admin duyệt" in response.json()["detail"]

    asyncio.run(scenario())
    assert not session.statements and not session.committed


@pytest.mark.parametrize("role", ["admin", "staff", "tourist"])
def test_menu_submission_requires_owner_role(role):
    app = FastAPI()
    app.include_router(owner_menus.router)
    app.dependency_overrides[get_db] = lambda: FakeSession()
    app.dependency_overrides[auth.doi_owner_da_duyet] = lambda: {"role": role}

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.post(
                f"/owner/pois/{uuid4()}/menu-submissions",
                json={"menus": [], "base_version": "a" * 64},
            )
            assert response.status_code == 403

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "item",
    [
        {"name": "   "},
        {"name": "Món", "price": -1},
        {"name": "Món", "price": "12.345"},
        {"name": "Món", "price": "1000000000000"},
        {"name": "Món", "owner_id": str(uuid4())},
    ],
)
def test_menu_submission_validates_items(item):
    from app.services.menu_review import MenuChange

    with pytest.raises(ValidationError):
        MenuChange.model_validate({"base_version": "a" * 64, "menus": [{"items": [item]}]})


def test_menu_submission_rejects_duplicate_foreign_and_stale_ids():
    from app.services.menu_review import MenuChange, MenuDraft, check_change, menu_version

    current = [MenuDraft(id=uuid4(), items=[{"id": uuid4(), "name": "Món"}])]
    with pytest.raises(ValidationError):
        MenuChange(base_version=menu_version(current), menus=current + current)
    foreign = MenuChange(base_version=menu_version(current), menus=[MenuDraft(id=uuid4())])
    with pytest.raises(HTTPException) as error:
        check_change(foreign, current)
    assert error.value.status_code == 422
    foreign_item = MenuChange(
        base_version=menu_version(current),
        menus=[MenuDraft(id=current[0].id, items=[{"id": uuid4(), "name": "Món khác"}])],
    )
    with pytest.raises(HTTPException) as error:
        check_change(foreign_item, current)
    assert error.value.status_code == 422
    with pytest.raises(HTTPException) as error:
        check_change(MenuChange(base_version="a" * 64, menus=current), current)
    assert error.value.status_code == 409


def test_menu_version_normalizes_price():
    from app.services.menu_review import MenuDraft, menu_version

    assert menu_version([MenuDraft(items=[{"name": "Món", "price": "25000.00"}])]) == menu_version(
        [MenuDraft(items=[{"name": "Món", "price": 25000}])]
    )


def test_menu_review_requires_login_and_verified_owner(monkeypatch):
    app = FastAPI()
    app.include_router(owner_menus.router)
    app.dependency_overrides[get_db] = lambda: FakeSession()

    async def scenario():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            path = f"/owner/pois/{uuid4()}/menu-draft"
            assert (await client.get(path)).status_code == 401
            app.dependency_overrides[auth.lay_user_hien_tai] = lambda: {
                "role": "poi_owner",
                "username": "pending@example.test",
            }
            from unittest.mock import AsyncMock

            monkeypatch.setattr(
                auth, "lay_user_theo_ten", AsyncMock(return_value={"is_poi_owner_verified": False})
            )
            assert (await client.get(path)).status_code == 403

    asyncio.run(scenario())


def test_poi_submission_does_not_silently_drop_menu_updates():
    from app.routers import owner

    session = FakeSession()
    body = owner.SubmissionNhap(
        poi_id=str(uuid4()), name="Quán", lat=10, lng=106, menu={"items": [{"name": "Món mới"}]}
    )
    with pytest.raises(HTTPException) as error:
        asyncio.run(owner.gui_submission(body, session, {"id": str(uuid4())}))
    assert error.value.status_code == 422
    assert not session.statements and not session.committed


def test_owner_review_routes_are_unique():
    from fastapi.routing import APIRoute

    from app.routers import owner

    routes = [
        (route.path, method)
        for route in owner.router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    ]
    assert ("/owner/submissions/{sid}/approve", "POST") in routes
    assert len(routes) == len(set(routes))
