"""PostgreSQL-backed owner registration, POI submission, and notification routes."""

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import ghi_audit
from app.auth import (
    YeuCauDangNhap,
    YeuCauOwnerDuyet,
    bam_mat_khau,
    doi_quyen,
)
from app.limits import MAX_ADMIN_NOTE, MAX_MO_TA, MAX_TEN, MAX_TEXT_TTS, LangField, MatKhauDangKy
from app.pii import giai_ma_pii, ma_hoa_pii
from app.postgres import get_db
from app.services.audio_svc import NGON_NGU_AUDIO
from app.services.localization import ghi_log_dich, luu_ban_dich
from app.services.pg_identity import resolve_user_id, user_label
from app.services.ratelimit import khoa_cho, kiem_tra
from app.services.tasks import quan_ly_tasks
from app.services.translation_provider import (
    DEEPL_TARGET_LANGUAGES,
    TranslationConfigurationError,
    TranslationProviderError,
    translate_poi,
)

router = APIRouter(tags=["owner"])

DuocQuanLyUser = doi_quyen("user:update")
DuocDuyetPoi = doi_quyen("poi:approve")


class DangKyOwner(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    password: MatKhauDangKy
    cccd: str = Field(min_length=9, max_length=20, pattern=r"^[0-9]{9,20}$")


class XetDuyet(BaseModel):
    admin_note: str = Field(default="", max_length=MAX_ADMIN_NOTE)


class SubmissionNhap(BaseModel):
    poi_id: str | None = None
    name: str = Field(min_length=1, max_length=MAX_TEN)
    description: str = Field(default="", max_length=MAX_MO_TA)
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)


class LocalizationYeuCau(BaseModel):
    lang: LangField
    name: str = Field(min_length=1, max_length=MAX_TEN)
    description: str = Field(default="", max_length=MAX_MO_TA)


class LocalizationPreviewYeuCau(BaseModel):
    lang: LangField


class AudioTaskYeuCau(BaseModel):
    lang: LangField


def doi_id(poi_id: str) -> UUID:
    try:
        return UUID(poi_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=400, detail="Id không đúng định dạng") from None


def _json_value(value: object) -> dict:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        parsed = json.loads(value)
        if isinstance(parsed, dict):
            return parsed
    return {}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None

#kiểm tra quyền sở hữu POI của owner 
async def _poi_cua_owner(db: AsyncSession, poi_id: str, user: dict) -> dict:
    #truy vấn owner sỡ hữu poi nào
    result = await db.execute(
        text(
            """
            SELECT id, name, COALESCE(description, '') AS description
            FROM pois
            WHERE id = :poi_id AND owner_id = :owner_id
            """
        ),
        {"poi_id": doi_id(poi_id), "owner_id": await resolve_user_id(db, user)},
    )
    poi = result.mappings().one_or_none()
    if poi is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy POI")
    return dict(poi)


@router.post("/owner/register", summary="Đăng ký làm chủ quán")
async def dang_ky(
    body: DangKyOwner,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    encrypted_cccd = ma_hoa_pii(body.cccd)
    if encrypted_cccd is None:
        raise HTTPException(status_code=500, detail="Chưa cấu hình mã hóa PII")

    existing = await db.execute(
        text("SELECT id FROM users WHERE lower(email) = lower(:email) LIMIT 1"),
        {"email": body.username},
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=400, detail="Tên đăng nhập đã dùng")

    user_result = await db.execute(
        text(
            """
            INSERT INTO users (email, password_hash, full_name, account_status)
            VALUES (:email, :password_hash, :full_name, 'pending')
            RETURNING id
            """
        ),
        {
            "email": body.username,
            "password_hash": bam_mat_khau(body.password),
            "full_name": body.username,
        },
    )
    user_id = UUID(str(user_result.scalar_one()))
    await db.execute(
        text(
            """
            INSERT INTO owner_registrations (
                user_id, submitted_data, verification_data_enc
            )
            VALUES (:user_id, CAST(:submitted_data AS jsonb), :verification_data)
            """
        ),
        {
            "user_id": user_id,
            "submitted_data": json.dumps({"username": body.username}),
            "verification_data": encrypted_cccd.encode("utf-8"),
        },
    )
    await db.commit()
    return {"ok": True, "status": "pending"}


@router.get("/owner/registration-status", summary="Xem trạng thái duyệt")
async def xem_trang_thai(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauDangNhap,
) -> dict:
    user_id = await resolve_user_id(db, user)
    result = await db.execute(
        text(
            """
            SELECT status, COALESCE(admin_note, '') AS admin_note
            FROM owner_registrations
            WHERE user_id = :user_id
            ORDER BY submitted_at DESC
            LIMIT 1
            """
        ),
        {"user_id": user_id},
    )
    registration = result.mappings().one_or_none()
    if registration is None:
        raise HTTPException(status_code=404, detail="Chưa đăng ký")
    return {"status": registration["status"], "admin_note": registration["admin_note"]}


@router.get("/owner/registrations", summary="Liệt kê đơn chờ duyệt")
async def liet_ke_don(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = DuocQuanLyUser,
) -> list[dict]:
    result = await db.execute(
        text(
            """
            SELECT COALESCE(r.submitted_data ->> 'username', u.email) AS username,
                   r.status
            FROM owner_registrations AS r
            JOIN users AS u ON u.id = r.user_id
            WHERE r.status = 'pending'
            ORDER BY r.submitted_at
            LIMIT 100
            """
        )
    )
    return [dict(row) for row in result.mappings().all()]


@router.post("/owner/registrations/{username}/approve", summary="Duyệt chủ quán")
async def duyet(
    username: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_duyet: dict = DuocQuanLyUser,
) -> dict:
    reviewer_id = await resolve_user_id(db, user_duyet)
    registration_result = await db.execute(
        text(
            """
            SELECT r.id, r.user_id
            FROM owner_registrations AS r
            JOIN users AS u ON u.id = r.user_id
            WHERE r.status = 'pending'
              AND lower(COALESCE(r.submitted_data ->> 'username', u.email))
                    = lower(:username)
            ORDER BY r.submitted_at DESC
            LIMIT 1
            FOR UPDATE OF r
            """
        ),
        {"username": username},
    )
    registration = registration_result.mappings().one_or_none()
    if registration is None:
        raise HTTPException(status_code=404, detail="Không có đơn chờ")
    owner_id = UUID(str(registration["user_id"]))
    if reviewer_id is not None and owner_id == reviewer_id:
        raise HTTPException(status_code=403, detail="Không được tự duyệt đơn của mình")

    await db.execute(
        text(
            """
            UPDATE owner_registrations
            SET status = 'approved', reviewed_by = :reviewer_id,
                reviewed_at = now(), updated_at = now()
            WHERE id = :registration_id
            """
        ),
        {"registration_id": registration["id"], "reviewer_id": reviewer_id},
    )
    await db.execute(
        text(
            """
            UPDATE users
            SET account_status = 'active', owner_verified_at = now(), updated_at = now()
            WHERE id = :owner_id
            """
        ),
        {"owner_id": owner_id},
    )
    await db.execute(
        text(
            """
            INSERT INTO user_roles (user_id, role_id, assigned_by)
            SELECT :owner_id, r.id, :reviewer_id
            FROM roles AS r
            WHERE upper(r.code) IN ('OWNER', 'POI_OWNER')
            ON CONFLICT (user_id, role_id) DO NOTHING
            """
        ),
        {"owner_id": owner_id, "reviewer_id": reviewer_id},
    )
    await ghi_audit(db, user_label(user_duyet), "owner:approve", f"owner:{username}")
    await db.commit()
    return {"ok": True}


@router.post("/owner/registrations/{username}/reject", summary="Từ chối đơn")
async def tu_choi(
    username: str,
    body: XetDuyet,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_duyet: dict = DuocQuanLyUser,
) -> dict:
    if not body.admin_note.strip():
        raise HTTPException(status_code=400, detail="Từ chối phải có ghi chú")
    reviewer_id = await resolve_user_id(db, user_duyet)
    result = await db.execute(
        text(
            """
            SELECT r.id, r.user_id
            FROM owner_registrations AS r
            JOIN users AS u ON u.id = r.user_id
            WHERE r.status = 'pending'
              AND lower(COALESCE(r.submitted_data ->> 'username', u.email))
                    = lower(:username)
            ORDER BY r.submitted_at DESC
            LIMIT 1
            FOR UPDATE OF r
            """
        ),
        {"username": username},
    )
    registration = result.mappings().one_or_none()
    if registration is None:
        raise HTTPException(status_code=404, detail="Không có đơn chờ")
    owner_id = UUID(str(registration["user_id"]))
    if reviewer_id is not None and owner_id == reviewer_id:
        raise HTTPException(status_code=403, detail="Không được tự xử đơn của mình")

    await db.execute(
        text(
            """
            UPDATE owner_registrations
            SET status = 'rejected', admin_note = :admin_note,
                reviewed_by = :reviewer_id, reviewed_at = now(), updated_at = now()
            WHERE id = :registration_id
            """
        ),
        {
            "admin_note": body.admin_note,
            "reviewer_id": reviewer_id,
            "registration_id": registration["id"],
        },
    )
    await db.execute(
        text(
            """
            UPDATE users SET account_status = 'rejected', updated_at = now()
            WHERE id = :owner_id AND account_status = 'pending'
            """
        ),
        {"owner_id": owner_id},
    )
    await ghi_audit(db, user_label(user_duyet), "owner:reject", f"owner:{username}")
    await db.commit()
    return {"ok": True}


@router.post("/owner/submissions", summary="Gửi tạo/sửa POI chờ duyệt")
async def gui_submission(
    body: SubmissionNhap,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    owner_id = await resolve_user_id(db, user)
    poi_id = doi_id(body.poi_id) if body.poi_id else None
    if poi_id is not None:
        result = await db.execute(
            text("SELECT owner_id FROM pois WHERE id = :poi_id"),
            {"poi_id": poi_id},
        )
        poi = result.mappings().one_or_none()
        if poi is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy POI")
        existing_owner = poi["owner_id"]
        if existing_owner is not None and UUID(str(existing_owner)) != owner_id:
            raise HTTPException(status_code=403, detail="Không phải quán của bạn")

    snapshot = {
        "name": body.name,
        "description": body.description,
        "lat": body.lat,
        "lng": body.lng,
    }
    result = await db.execute(
        text(
            """
            INSERT INTO poi_submissions (
                owner_id, poi_id, submission_type, content_snapshot, status
            )
            VALUES (
                :owner_id, :poi_id, :submission_type,
                CAST(:content_snapshot AS jsonb), 'pending'
            )
            RETURNING id
            """
        ),
        {
            "owner_id": owner_id,
            "poi_id": poi_id,
            "submission_type": "update" if poi_id else "create",
            "content_snapshot": json.dumps(snapshot),
        },
    )
    submission_id = result.scalar_one()
    await db.commit()
    return {"ok": True, "submission_id": str(submission_id)}


@router.get("/owner/pois", summary="Danh sách POI của tôi")
async def pois_cua_toi(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> list[dict]:
    owner_id = await resolve_user_id(db, user)
    result = await db.execute(
        text(
            """
            SELECT p.id::text AS id, p.name, COALESCE(p.description, '') AS description,
                   p.latitude::double precision AS lat,
                   p.longitude::double precision AS lng,
                   p.trigger_radius_m AS trigger_radius,
                   p.publication_status,
                   p.is_active,
                   COALESCE(img.images, '[]'::json) AS images,
                   loc.audio_url
            FROM pois AS p
            LEFT JOIN LATERAL (
                SELECT l.audio_url
                FROM poi_localizations AS l
                WHERE l.poi_id = p.id
                ORDER BY CASE WHEN l.language_code = 'vi' THEN 0 ELSE 1 END,
                         l.language_code
                LIMIT 1
            ) AS loc ON TRUE
            LEFT JOIN LATERAL (
                SELECT json_agg(i.public_url ORDER BY i.sort_order, i.created_at)
                       FILTER (WHERE i.public_url IS NOT NULL) AS images
                FROM poi_images AS i
                WHERE i.poi_id = p.id
            ) AS img ON TRUE
            WHERE p.owner_id = :owner_id
            ORDER BY p.name, p.id
            LIMIT 100
            """
        ),
        {"owner_id": owner_id},
    )
    return [dict(row) for row in result.mappings().all()]

# API 1: GET - LẤY DANH SÁCH BẢN DỊCH POI CỦA OWNER
@router.get("/owner/pois/{poi_id}/localizations", summary="Bản dịch POI của Owner")
async def localizations_cua_toi(
    poi_id: str,# ID của địa điểm cần lấy bản dịch
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    poi = await _poi_cua_owner(db, poi_id, user)
    # Truy vấn danh sách bản dịch từ bảng poi_localizations
    result = await db.execute(
        text(
            """
            SELECT language_code AS lang,
                   localized_name AS name,
                   localized_description AS description,
                   audio_url,
                   audio_status,
                   updated_at
            FROM poi_localizations
            WHERE poi_id = :poi_id
            ORDER BY language_code
            """
        ),
        {"poi_id": poi["id"]},# Truyền ID POI vào câu SQL
    )
    # Trả về thông tin gốc và danh sách bản dịch
    return {
        "poi_id": poi_id,
        # Nội dung gốc của POI bằng tiếng Việt
        "source": {"lang": "vi", "name": poi["name"], "description": poi["description"]},
        "localizations": [
            {
                **dict(row),# Chuyển dữ liệu SQL thành dictionary
                "updated_at": _iso(row["updated_at"]),
            }
            for row in result.mappings().all()
        ],
    }

# API 2: PUT - OWNER TẠO HOẶC CẬP NHẬT BẢN DỊCH THỦ CÔNG
@router.put("/owner/pois/{poi_id}/localizations", summary="Tạo hoặc cập nhật bản dịch POI")
async def cap_nhat_localization_cua_toi(
    poi_id: str,
    body: LocalizationYeuCau,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    # Kiểm tra quyền sở hữu địa điểm
    poi = await _poi_cua_owner(db, poi_id, user)
    if body.lang not in DEEPL_TARGET_LANGUAGES:
        raise HTTPException(status_code=422, detail="Ngôn ngữ đích không được hỗ trợ")
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="Tên bản dịch không được để trống")
    await kiem_tra(db, khoa_cho(request, user), "/owner/pois/localizations/save")
    localization = await luu_ban_dich(
        db, UUID(str(poi["id"])), body.lang, name, body.description.strip()
    )
    await ghi_log_dich(db, user["username"], f"poi:{poi_id}:{body.lang}:manual")
    return localization


@router.post(
    "/owner/pois/{poi_id}/localizations/preview",
    summary="Xem trước bản dịch POI",
)
async def xem_truoc_localization_cua_toi(
    poi_id: str,
    body: LocalizationPreviewYeuCau,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    if body.lang not in DEEPL_TARGET_LANGUAGES:
        raise HTTPException(status_code=422, detail="Ngôn ngữ đích không được hỗ trợ")
    poi = await _poi_cua_owner(db, poi_id, user)
    await kiem_tra(db, khoa_cho(request, user), "/owner/pois/localizations/preview")
    try:
        translation = await translate_poi(poi["name"], poi["description"], body.lang)
    except TranslationConfigurationError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except TranslationProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    return {"poi_id": poi_id, "lang": body.lang, **translation}


@router.post(
    "/owner/pois/{poi_id}/localizations/translate",
    summary="Yêu cầu dịch và lưu bản dịch POI",
)
async def dich_localization_cua_toi(
    poi_id: str,
    body: LocalizationPreviewYeuCau,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    if body.lang not in DEEPL_TARGET_LANGUAGES:
        raise HTTPException(status_code=422, detail="Ngôn ngữ đích không được hỗ trợ")
    poi = await _poi_cua_owner(db, poi_id, user)
    await kiem_tra(db, khoa_cho(request, user), "/owner/pois/localizations/translate")
    try:
        translation = await translate_poi(poi["name"], poi["description"], body.lang)
    except TranslationConfigurationError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except TranslationProviderError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error
    localization = await luu_ban_dich(
        db,
        UUID(str(poi["id"])),
        body.lang,
        translation["name"],
        translation["description"],
    )
    await ghi_log_dich(db, user["username"], f"poi:{poi_id}:{body.lang}")
    return localization


@router.get("/owner/audio/tasks", summary="Tác vụ audio thuộc POI của Owner")
async def audio_tasks_cua_toi(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> list[dict]:
    owner_id = await resolve_user_id(db, user)
    result = await db.execute(
        text(
            """
            SELECT t.id::text AS task_id,
                   t.poi_id::text AS poi_id,
                   p.name AS poi_name,
                   t.language_code AS lang,
                   t.task_status AS db_status,
                   t.progress_percent AS progress,
                   t.error_message AS loi,
                   t.updated_at
            FROM audio_tasks AS t
            JOIN pois AS p ON p.id = t.poi_id
            WHERE p.owner_id = :owner_id
            ORDER BY t.updated_at DESC, t.created_at DESC
            LIMIT 100
            """
        ),
        {"owner_id": owner_id},
    )
    trang_thai = {
        "queued": "queued",
        "processing": "running",
        "completed": "done",
        "failed": "error",
        "cancelled": "canceled",
        "paused": "paused",
    }
    tasks = []
    for row in result.mappings().all():
        task = dict(row)
        task["task_id"] = UUID(task["task_id"]).hex
        db_status = task.pop("db_status")
        task["status"] = trang_thai.get(db_status, db_status)
        task["updated_at"] = _iso(task["updated_at"])
        tasks.append(task)
    return tasks


@router.post("/owner/pois/{poi_id}/audio-tasks", summary="Tạo tác vụ TTS cho POI")
async def tao_audio_task_cua_toi(
    poi_id: str,
    body: AudioTaskYeuCau,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    if body.lang not in NGON_NGU_AUDIO:
        raise HTTPException(status_code=422, detail="Ngôn ngữ TTS không được hỗ trợ")
    poi = await _poi_cua_owner(db, poi_id, user)
    result = await db.execute(
        text(
            """
            SELECT localized_name AS name,
                   COALESCE(localized_description, '') AS description,
                   audio_url,
                   EXISTS (
                       SELECT 1
                       FROM audio_tasks AS t
                       WHERE t.poi_id = l.poi_id
                         AND t.language_code = l.language_code
                         AND t.task_status IN ('queued', 'processing', 'paused')
                   ) AS has_active_task
            FROM poi_localizations AS l
            WHERE l.poi_id = :poi_id AND l.language_code = :lang
            """
        ),
        {"poi_id": poi["id"], "lang": body.lang},
    )
    localization = result.mappings().one_or_none()
    if localization is None:
        raise HTTPException(status_code=409, detail="Hãy tạo bản dịch trước khi tạo audio")
    text_to_speak = (
        (localization["description"] or "").strip()
        or (localization["name"] or "").strip()
    )
    if not text_to_speak:
        raise HTTPException(status_code=422, detail="Nội dung bản dịch đang trống")
    if len(text_to_speak) > MAX_TEXT_TTS:
        raise HTTPException(
            status_code=422,
            detail=f"Nội dung TTS không được vượt quá {MAX_TEXT_TTS} ký tự",
        )
    if localization["audio_url"]:
        raise HTTPException(status_code=409, detail="Bản dịch đã có audio")
    if localization["has_active_task"]:
        raise HTTPException(status_code=409, detail="Tác vụ audio cho ngôn ngữ này đang chạy")

    await kiem_tra(db, khoa_cho(request, user), "/owner/audio/tasks/create")
    try:
        task_id = await quan_ly_tasks.xep_viec(str(poi["id"]), body.lang)
    except LookupError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {"task_id": task_id, "poi_id": poi_id, "lang": body.lang, "status": "queued"}


@router.post("/owner/audio/tasks/{task_id}/retry", summary="Thử lại tác vụ TTS thất bại")
async def thu_lai_audio_task_cua_toi(
    task_id: str,
    request: Request,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    task_uuid = doi_id(task_id)
    owner_id = await resolve_user_id(db, user)
    result = await db.execute(
        text(
            """
            SELECT t.poi_id::text AS poi_id,
                   t.language_code AS lang,
                   t.task_status AS db_status,
                   l.localized_name AS name,
                   COALESCE(l.localized_description, '') AS description,
                   l.audio_url,
                   EXISTS (
                       SELECT 1
                       FROM audio_tasks AS active
                       WHERE active.poi_id = t.poi_id
                         AND active.language_code = t.language_code
                         AND active.task_status IN ('queued', 'processing', 'paused')
                   ) AS has_active_task
            FROM audio_tasks AS t
            JOIN pois AS p ON p.id = t.poi_id
            LEFT JOIN poi_localizations AS l
                ON l.poi_id = t.poi_id AND l.language_code = t.language_code
            WHERE t.id = :task_id AND p.owner_id = :owner_id
            """
        ),
        {"task_id": task_uuid, "owner_id": owner_id},
    )
    task = result.mappings().one_or_none()
    if task is None:
        raise HTTPException(status_code=404, detail="Không tìm thấy tác vụ audio")
    if task["db_status"] != "failed":
        raise HTTPException(status_code=409, detail="Chỉ có thể thử lại tác vụ bị lỗi")
    if task["lang"] not in NGON_NGU_AUDIO:
        raise HTTPException(status_code=409, detail="Ngôn ngữ TTS của tác vụ không còn được hỗ trợ")
    if task["name"] is None:
        raise HTTPException(status_code=409, detail="Không tìm thấy nội dung bản dịch để thử lại")
    text_to_speak = (task["description"] or "").strip() or (task["name"] or "").strip()
    if not text_to_speak:
        raise HTTPException(status_code=422, detail="Nội dung bản dịch đang trống")
    if len(text_to_speak) > MAX_TEXT_TTS:
        raise HTTPException(
            status_code=422,
            detail=f"Nội dung TTS không được vượt quá {MAX_TEXT_TTS} ký tự",
        )
    if task["audio_url"]:
        raise HTTPException(status_code=409, detail="Bản dịch đã có audio")
    if task["has_active_task"]:
        raise HTTPException(status_code=409, detail="Đã có tác vụ audio khác đang chạy")

    await kiem_tra(db, khoa_cho(request, user), "/owner/audio/tasks/retry")
    try:
        retry_id = await quan_ly_tasks.xep_viec(task["poi_id"], task["lang"])
    except LookupError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return {
        "task_id": retry_id,
        "previous_task_id": task_uuid.hex,
        "poi_id": task["poi_id"],
        "lang": task["lang"],
        "status": "queued",
    }


@router.get("/owner/submissions/mine", summary="Submission của tôi")
async def submission_cua_toi(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> list[dict]:
    owner_id = await resolve_user_id(db, user)
    result = await db.execute(
        text(
            """
            SELECT s.id::text AS id, s.owner_id::text AS owner_id,
                   s.poi_id::text AS poi_id, s.content_snapshot AS data,
                   s.status, COALESCE(s.admin_note, '') AS admin_note,
                   s.submitted_at, s.submitted_at AS created_at, u.email AS username
            FROM poi_submissions AS s
            JOIN users AS u ON u.id = s.owner_id
            WHERE s.owner_id = :owner_id
            ORDER BY s.submitted_at DESC
            LIMIT 100
            """
        ),
        {"owner_id": owner_id},
    )
    return [
        {
            **dict(row),
            "data": _json_value(row["data"]),
            "submitted_at": _iso(row["submitted_at"]),
            "created_at": _iso(row["created_at"]),
        }
        for row in result.mappings().all()
    ]


@router.post("/owner/submissions/{sid}/approve", summary="Duyệt submission vào POI")
async def duyet_submission(
    sid: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_duyet: dict = DuocDuyetPoi,
) -> dict:
    submission_id = doi_id(sid)
    reviewer_id = await resolve_user_id(db, user_duyet)
    result = await db.execute(
        text(
            """
            SELECT id, owner_id, poi_id, submission_type, content_snapshot
            FROM poi_submissions
            WHERE id = :submission_id AND status = 'pending'
            FOR UPDATE
            """
        ),
        {"submission_id": submission_id},
    )
    submission = result.mappings().one_or_none()
    if submission is None:
        raise HTTPException(status_code=404, detail="Không có submission chờ")

    owner_id = UUID(str(submission["owner_id"]))
    snapshot = _json_value(submission["content_snapshot"])
    poi_id = submission["poi_id"]
    if poi_id is not None:
        poi_id = UUID(str(poi_id))
        poi_result = await db.execute(
            text("SELECT owner_id FROM pois WHERE id = :poi_id FOR UPDATE"),
            {"poi_id": poi_id},
        )
        poi = poi_result.mappings().one_or_none()
        if poi is None:
            raise HTTPException(
                status_code=409,
                detail="Đề xuất không còn khớp với quán hiện tại, cần gửi lại",
            )
        if poi["owner_id"] is not None and UUID(str(poi["owner_id"])) != owner_id:
            raise HTTPException(
                status_code=409,
                detail="Đề xuất không còn khớp với quán hiện tại, cần gửi lại",
            )
        poi_result = await db.execute(
            text(
                """
                UPDATE pois
                SET name = :name, description = :description,
                    latitude = :lat, longitude = :lng,
                    publication_status = 'pending_review', is_active = FALSE,
                    updated_by = :reviewer_id, updated_at = now()
                WHERE id = :poi_id
                RETURNING id
                """
            ),
            {
                **snapshot,
                "poi_id": poi_id,
                "reviewer_id": reviewer_id,
            },
        )
        poi_id = UUID(str(poi_result.scalar_one()))
    else:
        poi_result = await db.execute(
            text(
                """
                INSERT INTO pois (
                    name, description, category, address_line, latitude, longitude,
                    owner_id, publication_status, is_active, created_by, updated_by,
                    updated_at
                )
                VALUES (
                    :name, :description, 'other', '', :lat, :lng,
                    :owner_id, 'pending_review', FALSE, :owner_id, :reviewer_id,
                    now()
                )
                RETURNING id
                """
            ),
            {**snapshot, "owner_id": owner_id, "reviewer_id": reviewer_id},
        )
        poi_id = UUID(str(poi_result.scalar_one()))

    await db.execute(
        text(
            """
            UPDATE poi_submissions
            SET status = 'approved', reviewed_by = :reviewer_id,
                reviewed_at = now(), updated_at = now()
            WHERE id = :submission_id
            """
        ),
        {"submission_id": submission_id, "reviewer_id": reviewer_id},
    )
    await db.execute(
        text(
            """
            INSERT INTO owner_notifications (
                owner_id, notification_type, title, message, reference_type, reference_id
            )
            VALUES (
                :owner_id, 'poi_submission_approved', 'Đề xuất POI đã được duyệt',
                :message, 'poi', :poi_id
            )
            """
        ),
        {
            "owner_id": owner_id,
            "poi_id": poi_id,
            "message": f"Đề xuất cho '{snapshot.get('name', '')}' đã được duyệt",
        },
    )
    await ghi_audit(db, user_label(user_duyet), "poi:approve", f"submission:{submission_id}")
    await db.commit()
    return {"ok": True, "poi_id": str(poi_id)}


@router.post("/owner/submissions/{sid}/reject", summary="Từ chối submission POI")
async def tu_choi_submission(
    sid: str,
    body: XetDuyet,
    db: Annotated[AsyncSession, Depends(get_db)],
    user_duyet: dict = DuocDuyetPoi,
) -> dict:
    admin_note = body.admin_note.strip()
    if not admin_note:
        raise HTTPException(status_code=400, detail="Từ chối phải có ghi chú")

    submission_id = doi_id(sid)
    reviewer_id = await resolve_user_id(db, user_duyet)
    result = await db.execute(
        text(
            """
            SELECT id, owner_id
            FROM poi_submissions
            WHERE id = :submission_id AND status = 'pending'
            FOR UPDATE
            """
        ),
        {"submission_id": submission_id},
    )
    submission = result.mappings().one_or_none()
    if submission is None:
        raise HTTPException(status_code=404, detail="Không có submission chờ")

    owner_id = UUID(str(submission["owner_id"]))
    await db.execute(
        text(
            """
            UPDATE poi_submissions
            SET status = 'rejected', admin_note = :admin_note,
                reviewed_by = :reviewer_id, reviewed_at = now(), updated_at = now()
            WHERE id = :submission_id AND status = 'pending'
            """
        ),
        {
            "submission_id": submission_id,
            "reviewer_id": reviewer_id,
            "admin_note": admin_note,
        },
    )
    await db.execute(
        text(
            """
            INSERT INTO owner_notifications (
                owner_id, notification_type, title, message, reference_type, reference_id
            )
            VALUES (
                :owner_id, 'poi_submission_rejected', 'Đề xuất POI bị từ chối',
                :message, 'poi_submission', :submission_id
            )
            """
        ),
        {
            "owner_id": owner_id,
            "submission_id": submission_id,
            "message": f"Đề xuất POI bị từ chối: {admin_note}",
        },
    )
    await ghi_audit(db, user_label(user_duyet), "poi:reject", f"submission:{submission_id}")
    await db.commit()
    return {"ok": True}


@router.get("/owner/submissions/pending", summary="Submission chờ duyệt (admin)")
async def submission_cho_duyet(
    db: Annotated[AsyncSession, Depends(get_db)],
    user_duyet: dict = DuocDuyetPoi,
) -> list[dict]:
    result = await db.execute(
        text(
            """
            SELECT s.id::text AS id, u.email AS username,
                   COALESCE(s.content_snapshot ->> 'name', '') AS name,
                   s.submitted_at AS created_at
            FROM poi_submissions AS s
            JOIN users AS u ON u.id = s.owner_id
            WHERE s.status = 'pending'
            ORDER BY s.submitted_at
            LIMIT 100
            """
        )
    )
    return [{**dict(row), "created_at": _iso(row["created_at"])} for row in result.mappings().all()]


@router.get("/owner/notifications", summary="Thông báo của tôi")
async def thong_bao(
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> list[dict]:
    owner_id = await resolve_user_id(db, user)
    result = await db.execute(
        text(
            """
            SELECT id::text AS id, owner_id::text AS owner_id, notification_type,
                   title, message, reference_type, reference_id::text AS reference_id,
                   is_read AS "read", created_at, read_at
            FROM owner_notifications
            WHERE owner_id = :owner_id
            ORDER BY created_at DESC
            LIMIT 50
            """
        ),
        {"owner_id": owner_id},
    )
    return [
        {**dict(row), "created_at": _iso(row["created_at"]), "read_at": _iso(row["read_at"])}
        for row in result.mappings().all()
    ]


@router.post("/owner/notifications/{nid}/read", summary="Đánh dấu đã đọc")
async def da_doc(
    nid: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    user: dict = YeuCauOwnerDuyet,
) -> dict:
    await db.execute(
        text(
            """
            UPDATE owner_notifications
            SET is_read = TRUE, read_at = now()
            WHERE id = :notification_id AND owner_id = :owner_id
            """
        ),
        {
            "notification_id": doi_id(nid),
            "owner_id": await resolve_user_id(db, user),
        },
    )
    await db.commit()
    return {"ok": True}


async def che_pii_cu(db: AsyncSession, gio_hien_tai: datetime) -> int:
    """Clear encrypted verification values older than the 180-day retention period."""
    threshold = gio_hien_tai - timedelta(days=180)
    result = await db.execute(
        text(
            """
            UPDATE owner_registrations
            SET verification_data_enc = NULL, updated_at = now()
            WHERE submitted_at < :threshold
              AND verification_data_enc IS NOT NULL
            RETURNING id
            """
        ),
        {"threshold": threshold},
    )
    count = len(result.scalars().all())
    await db.commit()
    return count


async def doc_cccd(username: str, db: AsyncSession) -> str | None:
    """Decrypt a registration's verification value only for an authorized caller."""
    result = await db.execute(
        text(
            """
            SELECT r.verification_data_enc
            FROM owner_registrations AS r
            JOIN users AS u ON u.id = r.user_id
            WHERE lower(COALESCE(r.submitted_data ->> 'username', u.email))
                    = lower(:username)
            ORDER BY r.submitted_at DESC
            LIMIT 1
            """
        ),
        {"username": username},
    )
    value = result.scalar_one_or_none()
    if value is None:
        return None
    try:
        encrypted = bytes(value).decode("utf-8")
    except (TypeError, ValueError, UnicodeDecodeError):
        return None
    return giai_ma_pii(encrypted)
