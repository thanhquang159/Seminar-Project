import { useCallback, useEffect, useRef, useState } from "react";
import { api, apiText } from "./api";
import { apiErrorMessage } from "./apiErrors";
import MenuReviewPreview, { type ReviewMenu } from "./MenuReviewPreview";

interface DonDangKy {
  username: string;
  status: string;
}

interface SubmissionChoDuyet {
  id: string;
  username: string;
  name: string;
  created_at: string | null;
  can_approve?: boolean;
  approval_blockers?: string[];
  data: {
    scope?: "menu";
    menus?: ReviewMenu[];
    previous_menus?: ReviewMenu[];
    address_line?: string;
    lat?: number;
    lng?: number;
    category?: string;
    source_language?: string;
    trigger_radius?: number;
    collision_check?: {
      kind: "none" | "geofence_overlap";
      overlaps?: Array<{
        name: string;
        distance_m: number;
        existing_radius_m: number;
      }>;
    };
    images?: Array<{ public_url: string; mime_type: string }>;
    menu?: {
      name?: string;
      description?: string;
      items?: { name: string; price?: number | null }[];
    } | null;
  };
}

// Chủ quán đăng ký ở portal Owner; admin duyệt ở đây thì họ mới gửi được quán.
// Hai hàng đợi vì một chủ quán phải qua hai cổng: duyệt tài khoản, rồi duyệt
// từng quán. Thiếu một trong hai thì vòng lặp "gửi → thông báo" không đóng.
export default function OwnerApprovals({
  onPoiApproved,
  onPendingChanged,
  refreshVersion = 0,
}: {
  onPoiApproved: () => void | Promise<void>;
  onPendingChanged?: () => void | Promise<void>;
  refreshVersion?: number;
}) {
  const [don, setDon] = useState<DonDangKy[]>([]);
  const [choDuyet, setChoDuyet] = useState<SubmissionChoDuyet[]>([]);
  const [ghiChu, setGhiChu] = useState<Record<string, string>>({});
  const [lyDoTuChoi, setLyDoTuChoi] = useState<Record<string, string>>({});
  const [loi, setLoi] = useState("");
  const [loiTai, setLoiTai] = useState("");
  const [thongBaoDuyet, setThongBaoDuyet] = useState("");
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  const processing = useRef(false);

  const tai = useCallback(async (force = false) => {
    // Truy vấn chậm được chạy xong; chỉ thao tác chủ động mới thay thế truy vấn đang chạy.
    if (!force && request.current && !request.current.signal.aborted) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const timeout = setTimeout(() => {
      controller.abort();
      setLoiTai("Tải danh sách quá lâu. Hệ thống sẽ tự thử lại.");
    }, 15_000);
    controller.signal.addEventListener("abort", () => clearTimeout(timeout), { once: true });
    try {
      const options: RequestInit = { signal: controller.signal, cache: "no-store" };
      const [registrations, submissions] = await Promise.allSettled([
        api<DonDangKy[]>("/owner/registrations", options),
        api<SubmissionChoDuyet[]>("/owner/submissions/pending", options),
      ]);
      // Phản hồi trước thao tác duyệt hoặc trước lần tải mới không được ghi đè danh sách.
      if (controller.signal.aborted) return;
      const errors: string[] = [];
      if (registrations.status === "fulfilled") setDon(registrations.value);
      else errors.push("Không tải được đơn đăng ký (cần quyền user:update).");
      if (submissions.status === "fulfilled") setChoDuyet(submissions.value);
      else errors.push("Không tải được quán chờ duyệt (cần quyền poi:approve).");
      setLoiTai(errors.join(" "));
    } finally {
      clearTimeout(timeout);
      if (request.current === controller) request.current = null;
    }
  }, []);

  const taiLai = async () => {
    await Promise.all([tai(true), onPendingChanged?.()]);
  };

  // Mỗi lần kiểm tra thông báo đều làm mới cả hai hàng đợi, kể cả khi tổng không đổi.
  // Chỉ tải danh sách ở đây để tránh vòng lặp tải danh sách → đếm → tải danh sách.
  useEffect(() => {
    if (!processing.current) void tai();
  }, [refreshVersion, tai]);

  useEffect(() => () => request.current?.abort(), []);

  const thucHien = async (
    path: string,
    label: string,
    body?: object,
    poiApproved = false,
    menuOnly = false,
  ) => {
    if (processing.current) return;
    processing.current = true;
    request.current?.abort();
    setBusy(true);
    setLoi("");
    setThongBaoDuyet("");
    try {
      const res = await apiText(path, {
        method: "POST",
        ...(body
          ? {
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(body),
            }
          : {}),
      });
      if (!res.ok) {
        setLoi(await apiErrorMessage(res, `${label} thất bại`));
        return;
      }
      setThongBaoDuyet(
        menuOnly
          ? "Đã duyệt và áp dụng thực đơn. Trạng thái công khai của POI được giữ nguyên."
          : poiApproved
          ? "Đã duyệt nội dung. POI chưa công khai: mở Quản lý POI, chuẩn bị English + Audio, kiểm tra điều kiện rồi bấm Công khai."
          : `${label} thành công.`,
      );
      await taiLai();
      if (poiApproved) {
        try {
          await onPoiApproved();
        } catch {
          setLoi(
            "Đã duyệt thành công nhưng chưa tải lại được danh sách POI. Vui lòng tải lại trang.",
          );
        }
      }
    } catch {
      setLoi(
        "Không kết nối được máy chủ. Vui lòng kiểm tra kết nối và thử lại.",
      );
    } finally {
      processing.current = false;
      setBusy(false);
    }
  };

  const duyetTaiKhoan = async (ten: string) => {
    await thucHien(
      `/owner/registrations/${encodeURIComponent(ten)}/approve`,
      "Duyệt tài khoản",
    );
  };

  const tuChoi = async (ten: string) => {
    const note = (ghiChu[ten] ?? "").trim();
    if (note === "") {
      setLoi("Từ chối phải có ghi chú để chủ quán biết cần bổ sung gì");
      return;
    }
    await thucHien(
      `/owner/registrations/${encodeURIComponent(ten)}/reject`,
      "Từ chối tài khoản",
      { admin_note: note },
    );
  };

  // Duyệt quán sẽ tạo POI và bắn thông báo cho chủ quán — đúng mốc mà E2E kiểm.
  const duyetQuan = async (id: string) => {
    await thucHien(
      `/owner/submissions/${id}/approve`,
      "Duyệt quán",
      undefined,
      true,
      choDuyet.find((submission) => submission.id === id)?.data.scope === "menu",
    );
  };

  const tuChoiQuan = async (id: string) => {
    const admin_note = (lyDoTuChoi[id] ?? "").trim();
    if (admin_note === "") {
      setLoi(
        "Vui lòng nhập lý do từ chối để chủ quán biết nội dung cần chỉnh sửa",
      );
      return;
    }
    await thucHien(`/owner/submissions/${id}/reject`, "Từ chối quán", {
      admin_note,
    });
  };

  return (
    <div className="card">
      <div className="section-header">
        <div>
          <h3 className="card__title">Kiểm duyệt chủ quán</h3>
          <p className="card__subtitle">
            Chỉ hiển thị hồ sơ và đề xuất đang chờ duyệt. Quán đã duyệt được
            quản lý và công khai tại danh sách POI; quán do Admin tạo trực tiếp
            không có đơn Owner chờ duyệt.
          </p>
        </div>
        <button
          type="button"
          className="btn btn--secondary btn--sm"
          disabled={busy}
          onClick={() => void taiLai()}
        >
          Tải lại danh sách
        </button>
      </div>

      {/* 1. Hàng đợi đơn đăng ký chủ quán */}
      <div className="approval-section mt">
        <div className="spread">
          <h4 className="approval-subtitle">
            1. Đơn đăng ký tài khoản chủ quán
          </h4>
          <span className="badge badge--neutral">{don.length} đơn</span>
        </div>

        {don.length === 0 ? (
          <div className="empty-state">
            <p className="muted">Không có đơn đăng ký nào đang chờ duyệt.</p>
          </div>
        ) : (
          <div className="table-responsive mt">
            <table className="table">
              <thead>
                <tr>
                  <th>Tài khoản & Ghi chú từ chối</th>
                  <th style={{ textAlign: "right", width: 200 }}>Xử lý</th>
                </tr>
              </thead>
              <tbody>
                {don.map((d) => (
                  <tr key={d.username}>
                    <td>
                      <div className="user-approval-cell">
                        <span className="user-avatar-tag">
                          <svg
                            width="15"
                            height="15"
                            viewBox="0 0 24 24"
                            fill="none"
                            stroke="currentColor"
                            strokeWidth="1.75"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                          >
                            <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
                            <circle cx="12" cy="7" r="4" />
                          </svg>
                          {d.username}
                        </span>
                        <div className="field mt-xs">
                          <input
                            className="input input--sm"
                            placeholder="Ghi chú khi từ chối"
                            value={ghiChu[d.username] ?? ""}
                            onChange={(e) =>
                              setGhiChu({
                                ...ghiChu,
                                [d.username]: e.target.value,
                              })
                            }
                          />
                        </div>
                      </div>
                    </td>
                    <td
                      style={{
                        textAlign: "right",
                        verticalAlign: "middle",
                        whiteSpace: "nowrap",
                      }}
                    >
                      <button
                        className="btn btn--sm btn--primary mr-xs"
                        type="button"
                        disabled={busy}
                        onClick={() => void duyetTaiKhoan(d.username)}
                      >
                        Duyệt
                      </button>
                      <button
                        className="btn btn--sm btn--danger"
                        type="button"
                        disabled={busy}
                        onClick={() => void tuChoi(d.username)}
                      >
                        Từ chối
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 2. Hàng đợi quán chờ duyệt */}
      <div className="approval-section mt-lg">
        <div className="spread">
          <h4 className="approval-subtitle">
            2. Nội dung POI và thực đơn chờ duyệt
          </h4>
          <span className="badge badge--neutral">{choDuyet.length} quán</span>
        </div>

        {choDuyet.length === 0 ? (
          <div className="empty-state">
            <p className="muted">Không có quán nào đang chờ duyệt.</p>
          </div>
        ) : (
          <div className="table-responsive mt">
            <table className="table">
              <thead>
                <tr>
                  <th>Tên quán ăn đề xuất & lý do từ chối</th>
                  <th>Chủ quán gửi</th>
                  <th style={{ textAlign: "right", width: 140 }}>Hành động</th>
                </tr>
              </thead>
              <tbody>
                {choDuyet.map((s) => (
                  <tr key={s.id}>
                    <td>
                      <strong className="poi-title-cell">{s.name}</strong>
                      {s.approval_blockers?.map((reason) => (
                        <p key={reason} className="notice notice--warn">
                          {reason}
                        </p>
                      ))}
                      <div className="muted mt-xs" hidden={s.data.scope === "menu"}>
                        {s.data.address_line || "Chưa có địa chỉ"} ·{" "}
                        {typeof s.data.lat === "number" &&
                        typeof s.data.lng === "number"
                          ? `${s.data.lat}, ${s.data.lng}`
                          : "Chưa có tọa độ"}
                        {typeof s.data.trigger_radius === "number"
                          ? ` · Geofence ${s.data.trigger_radius} m`
                          : ""}
                        {s.data.category
                          ? ` · Danh mục ${s.data.category}`
                          : ""}
                        {s.data.source_language
                          ? ` · Ngôn ngữ nguồn ${s.data.source_language}`
                          : ""}
                      </div>
                      {s.data.collision_check?.kind === "geofence_overlap" && (
                        <p className="notice notice--warn mt-xs">
                          Cảnh báo geofence chồng lấn với:{" "}
                          {s.data.collision_check.overlaps
                            ?.map((item) => item.name)
                            .join(", ") || "POI gần đó"}
                        </p>
                      )}
                      {s.data.images && s.data.images.length > 0 && (
                        <div className="muted mt-xs">
                          Hình ảnh đính kèm: {s.data.images.length}/8
                        </div>
                      )}
                      {s.data.scope === "menu" && <>
                        <span className="badge badge--warn">Cập nhật thực đơn</span>
                        <MenuReviewPreview title="Thực đơn trước thay đổi" menus={s.data.previous_menus ?? []} />
                        <MenuReviewPreview title="Thực đơn đề xuất" menus={s.data.menus ?? []} />
                      </>}
                      {s.data.menu && <MenuReviewPreview title="Thực đơn quán mới" menus={[s.data.menu]} />}
                      <input
                        className="input input--sm mt-xs"
                        aria-label={`Lý do từ chối ${s.name}`}
                        placeholder="Nhập lý do nếu từ chối"
                        value={lyDoTuChoi[s.id] ?? ""}
                        onChange={(event) =>
                          setLyDoTuChoi({
                            ...lyDoTuChoi,
                            [s.id]: event.target.value,
                          })
                        }
                      />
                    </td>
                    <td>
                      <span className="badge badge--neutral">{s.username}</span>
                    </td>
                    <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                      <button
                        className="btn btn--sm btn--primary"
                        type="button"
                        disabled={busy || s.can_approve === false}
                        onClick={() => void duyetQuan(s.id)}
                      >
                        {s.data.scope === "menu" ? "Duyệt thực đơn" : "Duyệt quán"}
                      </button>
                      <button
                        className="btn btn--sm btn--danger ml"
                        type="button"
                        disabled={busy}
                        onClick={() => void tuChoiQuan(s.id)}
                      >
                        Từ chối
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {thongBaoDuyet && (
        <div className="notice notice--ok mt" role="status">
          {thongBaoDuyet}
        </div>
      )}
      {(loi !== "" || loiTai !== "") && (
        <div className="notice notice--error mt" role="alert">
          {[loi, loiTai].filter(Boolean).join(" ")}
        </div>
      )}
    </div>
  );
}
