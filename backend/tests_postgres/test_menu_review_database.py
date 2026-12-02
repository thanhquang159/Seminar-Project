"""Kiểm thử HTTP và PostgreSQL thật; toàn bộ dữ liệu thử được rollback."""

import asyncio
from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app import auth
from app.api import pois as public_pois
from app.postgres import engine, get_db
from app.routers import owner, owner_menus
from app.routers.owner_auth import lay_phien_owner
from app.services.publication import read_publication


def test_menu_review_workflow_on_postgres(pytestconfig):
    if not pytestconfig.getoption("--run-publication-db"):
        pytest.skip("Thêm --run-publication-db để kiểm thử PostgreSQL và rollback")

    async def scenario():
        engine.echo = False
        owner_id, admin_id, stranger_id, poi_id = [uuid4() for _ in range(4)]
        try:
            async with engine.connect() as connection:
                transaction = await connection.begin()
                try:
                    async with AsyncSession(
                        bind=connection, join_transaction_mode="create_savepoint"
                    ) as db:
                        for user_id in (owner_id, admin_id, stranger_id):
                            await db.execute(
                                text("""
                                INSERT INTO users (id,email,password_hash,full_name,account_status,owner_verified_at)
                                VALUES (:id,:email,'unused-test-hash','Menu review test','active',now())
                            """),
                                {"id": user_id, "email": f"menu-{user_id}@example.test"},
                            )
                        await db.execute(
                            text("""
                            INSERT INTO pois (id,name,description,address_line,category,latitude,longitude,owner_id,
                                              publication_status,is_active)
                            VALUES (:id,'Menu review test','Description','Test address','cafe',10.78,106.69,:owner,'published',TRUE)
                        """),
                            {"id": poi_id, "owner": owner_id},
                        )
                        await db.commit()
                        customer = {
                            "id": str(owner_id),
                            "username": f"menu-{owner_id}@example.test",
                            "role": "poi_owner",
                            "permissions": [],
                        }
                        admin = {
                            "id": str(admin_id),
                            "username": f"menu-{admin_id}@example.test",
                            "role": "admin",
                            "permissions": ["poi:approve"],
                        }
                        current_user = customer
                        app = FastAPI()
                        for router in (owner.router, owner_menus.router, public_pois.router):
                            app.include_router(router)
                        app.dependency_overrides[get_db] = lambda: db
                        app.dependency_overrides[auth.lay_user_hien_tai] = lambda: current_user
                        app.dependency_overrides[auth.doi_owner_da_duyet] = lambda: current_user
                        app.dependency_overrides[lay_phien_owner] = lambda: current_user
                        draft_path = f"/owner/pois/{poi_id}/menu-draft"
                        submit_path = f"/owner/pois/{poi_id}/menu-submissions"
                        public_path = f"/poi/{poi_id}/menus"
                        async with AsyncClient(
                            transport=ASGITransport(app=app), base_url="http://test"
                        ) as client:

                            async def draft():
                                response = await client.get(draft_path)
                                assert response.status_code == 200, response.text
                                return response.json()

                            async def submit(payload):
                                response = await client.post(submit_path, json=payload)
                                assert response.status_code == 201, response.text
                                return response.json()["submission_id"]

                            initial = await draft()
                            current_user = {**customer, "id": str(stranger_id)}
                            assert (await client.get(draft_path)).status_code == 404
                            assert (await client.post(submit_path, json=initial)).status_code == 404
                            current_user = customer
                            assert (await client.post(submit_path, json=initial)).status_code == 422
                            proposed = {
                                **initial,
                                "menus": [
                                    {
                                        "name": "Món chính",
                                        "items": [
                                            {
                                                "name": "Bánh mì",
                                                "price": "25000.50",
                                                "description": "Thịt nướng",
                                                "image_url": "https://example.test/mon.jpg",
                                                "sort_order": 2,
                                            },
                                            {"name": "Món sẽ xóa", "price": None, "sort_order": 3},
                                        ],
                                    }
                                ],
                            }
                            sid = await submit(proposed)
                            assert (await client.get(public_path)).json() == []
                            assert (
                                await client.post(submit_path, json=proposed)
                            ).status_code == 409
                            assert (await client.get("/owner/submissions/mine")).json()[0]["data"][
                                "scope"
                            ] == "menu"
                            assert (
                                await client.post(f"/owner/submissions/{sid}/approve")
                            ).status_code == 403
                            current_user = {**customer, "permissions": ["poi:approve"]}
                            assert (
                                await client.post(f"/owner/submissions/{sid}/approve")
                            ).status_code == 403
                            current_user = admin
                            pending = (await client.get("/owner/submissions/pending")).json()
                            row = next(row for row in pending if row["id"] == sid)
                            assert row["can_approve"] and row["data"]["previous_menus"] == []
                            approved = await client.post(f"/owner/submissions/{sid}/approve")
                            assert approved.status_code == 200, approved.text
                            assert approved.json()["scope"] == "menu"
                            # Duyệt menu không thay thế duyệt nội dung chính của POI.
                            readiness = (await read_publication(db, poi_id))["readiness"]
                            assert not readiness["review_approved"]
                            assert any(
                                "chưa được Admin duyệt nội dung" in reason
                                for reason in readiness["reasons"]
                            )
                            assert (
                                await client.post(f"/owner/submissions/{sid}/approve")
                            ).status_code == 404
                            public = (await client.get(public_path)).json()
                            assert len(public) == 1 and len(public[0]["items"]) == 2
                            assert float(public[0]["items"][0]["price"]) == 25000.5
                            menu_id = public[0]["id"]
                            item_id = public[0]["items"][0]["id"]

                            # Từ chối phải có lý do, không sửa dữ liệu chính thức.
                            current_user = customer
                            rejected_draft = await draft()
                            rejected_draft["menus"][0]["items"][0]["price"] = "30000"
                            rejected_id = await submit(rejected_draft)
                            assert (await client.get(public_path)).json() == public
                            current_user = admin
                            assert (
                                await client.post(
                                    f"/owner/submissions/{rejected_id}/reject",
                                    json={"admin_note": ""},
                                )
                            ).status_code == 400
                            assert (
                                await client.post(
                                    f"/owner/submissions/{rejected_id}/reject",
                                    json={"admin_note": "Kiểm tra giá"},
                                )
                            ).status_code == 200
                            assert (await client.get(public_path)).json() == public
                            current_user = customer
                            history = (await client.get("/owner/submissions/mine")).json()
                            assert (
                                next(row for row in history if row["id"] == rejected_id)[
                                    "admin_note"
                                ]
                                == "Kiểm tra giá"
                            )
                            notifications = await client.get("/owner/notifications")
                            assert notifications.status_code == 200
                            assert len(notifications.json()) == 2

                            # Cùng một lần duyệt có thể thêm, sửa, xóa; giữ mã món hiện có.
                            changed = await draft()
                            changed["menus"][0]["items"] = changed["menus"][0]["items"][:1]
                            changed["menus"][0]["items"][0].update(
                                price="32000", is_available=False
                            )
                            changed["menus"][0]["items"].append(
                                {"name": "Trà", "price": 10000, "sort_order": 4}
                            )
                            changed_id = await submit(changed)
                            current_user = admin
                            approved = await client.post(f"/owner/submissions/{changed_id}/approve")
                            assert approved.status_code == 200, approved.text
                            assert (await client.get(public_path)).json()[0]["id"] == menu_id
                            current_user = customer
                            saved = await draft()
                            kept = next(
                                item for item in saved["menus"][0]["items"] if item["id"] == item_id
                            )
                            assert not kept["is_available"] and float(kept["price"]) == 32000
                            assert {item["name"] for item in saved["menus"][0]["items"]} == {
                                "Bánh mì",
                                "Trà",
                            }
                            assert (await client.post(submit_path, json=changed)).status_code == 409

                            # Thực đơn đổi sau khi gửi: không duyệt đè bằng bản cũ.
                            stale = deepcopy(saved)
                            stale["menus"][0]["name"] = "Tên đề xuất cũ"
                            stale_id = await submit(stale)
                            await db.execute(
                                text("UPDATE menus SET name='Menu mới hơn' WHERE id=:id"),
                                {"id": UUID(menu_id)},
                            )
                            await db.commit()
                            current_user = admin
                            response = await client.post(f"/owner/submissions/{stale_id}/approve")
                            assert response.status_code == 409, response.text
                            assert (
                                await client.post(
                                    f"/owner/submissions/{stale_id}/reject",
                                    json={"admin_note": "Gửi lại bản mới"},
                                )
                            ).status_code == 200

                            # Xóa toàn bộ thực đơn cũng phải qua duyệt.
                            current_user = customer
                            clear = await draft()
                            clear["menus"] = []
                            clear_id = await submit(clear)
                            assert (await client.get(public_path)).json()
                            current_user = admin
                            response = await client.post(f"/owner/submissions/{clear_id}/approve")
                            assert response.status_code == 200, response.text
                            assert (await client.get(public_path)).json() == []
                            poi = (
                                (
                                    await db.execute(
                                        text(
                                            "SELECT publication_status,is_active FROM pois WHERE id=:id"
                                        ),
                                        {"id": poi_id},
                                    )
                                )
                                .mappings()
                                .one()
                            )
                            assert poi["publication_status"] == "published" and poi["is_active"]
                            assert (
                                await db.execute(
                                    text("SELECT count(*) FROM audit_logs WHERE resource_id=:id"),
                                    {"id": UUID(clear_id)},
                                )
                            ).scalar_one() == 1
                finally:
                    await transaction.rollback()
                assert (
                    await connection.execute(
                        text("SELECT count(*) FROM pois WHERE id=:id"), {"id": poi_id}
                    )
                ).scalar_one() == 0
        finally:
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), timeout=120))
