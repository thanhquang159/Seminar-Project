import { useEffect, useState } from 'react'
import { api, apiText } from './api'
import { apiErrorMessage } from './apiErrors'
import { layUrlAnh } from '../components/imageUtils'

interface MenuItem {
  id: string
  menu_id: string
  name: string
  description: string | null
  price: number | null
  currency_code: string
  image_url: string | null
  is_available: boolean
  sort_order: number
}

interface OwnerMenu {
  id: string
  poi_id: string
  name: string
  description: string | null
  is_active: boolean
  items: MenuItem[]
}

interface ItemDraft {
  name: string
  description: string
  price: string
  image_url: string
  is_available: boolean
}

const EMPTY_DRAFT: ItemDraft = {
  name: '',
  description: '',
  price: '',
  image_url: '',
  is_available: true,
}

export default function OwnerMenuManagement({
  pois,
}: {
  pois: { id: string; name: string }[]
}) {
  const [poiId, setPoiId] = useState(pois[0]?.id ?? '')
  const [menus, setMenus] = useState<OwnerMenu[]>([])
  const [drafts, setDrafts] = useState<Record<string, ItemDraft>>({})
  const [editing, setEditing] = useState<Record<string, ItemDraft>>({})
  const [loi, setLoi] = useState('')
  const [thongBao, setThongBao] = useState('')
  const [dangTai, setDangTai] = useState(true)
  const [baseVersion, setBaseVersion] = useState('')
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const [loadedPoiId, setLoadedPoiId] = useState('')
  const selectedPoiId = pois.some((poi) => poi.id === poiId) ? poiId : pois[0]?.id ?? ''

  useEffect(() => {
    let active = true
    if (!selectedPoiId) return
    api<{ base_version: string; menus: OwnerMenu[] }>(`/owner/pois/${selectedPoiId}/menu-draft`)
      .then((data) => {
        if (!active) return
        setMenus(data.menus.map((menu) => ({ ...menu, items: menu.items.map((item) => ({
          ...item, price: item.price === null ? null : Number(item.price),
        })) })))
        setBaseVersion(data.base_version)
        setLoadedPoiId(selectedPoiId)
        setDirty(false)
        setDrafts({})
        setEditing({})
      })
      .catch(() => {
        if (active) setLoi('Không tải được thực đơn của địa điểm này. Hãy tải lại.')
      })
      .finally(() => { if (active) setDangTai(false) })
    return () => { active = false }
  }, [selectedPoiId, reload])

  const taoMenu = () => {
    setMenus((all) => [...all, { id: `draft-${crypto.randomUUID()}`, poi_id: selectedPoiId,
      name: 'Menu chính', description: null, is_active: true, items: [] }])
    setDirty(true)
    setThongBao('Đã thêm vào bản đề xuất. Bấm Gửi thực đơn chờ duyệt để gửi Admin.')
  }

  const luuMon = (menuId: string, draft: ItemDraft, itemId?: string) => {
    if (!draft.name.trim()) { setLoi('Vui lòng nhập tên món.'); return }
    const price = draft.price.trim() ? Number(draft.price) : null
    if (price !== null && (!Number.isFinite(price) || price < 0 || price > 999999999999.99 || Math.abs(price * 100 - Math.round(price * 100)) > 0.001)) {
      setLoi('Giá món phải không âm, tối đa 12 chữ số nguyên và 2 chữ số thập phân.')
      return
    }
    setLoi('')
    setMenus((all) => all.map((menu) => {
      if (menu.id !== menuId) return menu
      const old = menu.items.find((item) => item.id === itemId)
      const item: MenuItem = { id: itemId ?? `draft-${crypto.randomUUID()}`, menu_id: menuId,
        name: draft.name.trim(), description: draft.description.trim() || null, price,
        image_url: draft.image_url.trim() || null, is_available: draft.is_available,
        currency_code: old?.currency_code ?? 'VND', sort_order: old?.sort_order ?? menu.items.length }
      return { ...menu, items: itemId ? menu.items.map((value) => value.id === itemId ? item : value) : [...menu.items, item] }
    }))
    setDrafts((all) => ({ ...all, [menuId]: EMPTY_DRAFT }))
    setEditing((all) => { const next = { ...all }; if (itemId) delete next[itemId]; return next })
    setDirty(true)
    setThongBao('Đã lưu vào bản đề xuất. Thực đơn công khai chỉ đổi sau khi Admin duyệt.')
  }

  const xoaMon = (menuId: string, itemId: string) => {
    if (!window.confirm('Xóa món này khỏi bản đề xuất thực đơn?')) return
    setMenus((all) => all.map((menu) => menu.id === menuId
      ? { ...menu, items: menu.items.filter((item) => item.id !== itemId) } : menu))
    setEditing((all) => { const next = { ...all }; delete next[itemId]; return next })
    setDirty(true)
  }

  const guiThucDon = async () => {
    if (busy || !dirty || loadedPoiId !== selectedPoiId) return
    if (Object.keys(editing).length || Object.values(drafts).some((draft) => draft.name || draft.price || draft.description || draft.image_url)) {
      setLoi('Hãy lưu hoặc hủy món đang nhập trước khi gửi thực đơn.')
      return
    }
    setBusy(true)
    setLoi('')
    setThongBao('')
    try {
      const response = await apiText(`/owner/pois/${selectedPoiId}/menu-submissions`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ base_version: baseVersion, menus: menus.map((menu) => ({
          id: menu.id.startsWith('draft-') ? null : menu.id,
          name: menu.name, description: menu.description, is_active: menu.is_active,
          items: menu.items.map((item) => ({
            name: item.name, description: item.description, price: item.price,
            currency_code: item.currency_code, image_url: item.image_url,
            is_available: item.is_available, sort_order: item.sort_order,
            id: item.id.startsWith('draft-') ? null : item.id,
          })),
        })) }),
      })
      if (!response.ok) { setLoi(await apiErrorMessage(response, 'Gửi thực đơn thất bại')); return }
      setDirty(false)
      setThongBao('Đã gửi thực đơn chờ Admin duyệt. Xem kết quả và lý do từ chối tại Lịch sử gửi duyệt.')
    } catch {
      setLoi('Không kết nối được máy chủ. Bản đề xuất vẫn được giữ để thử lại.')
    } finally { setBusy(false) }
  }

  return (
    <section className="card dashboard-content-card owner-menu-management">
      <div className="section-header">
        <div>
          <h2 className="card__title">Thực đơn</h2>
          <p className="card__subtitle">Thêm, sửa hoặc xóa món trong bản đề xuất rồi gửi Admin duyệt. Thực đơn công khai được giữ nguyên trong lúc chờ.</p>
        </div>
      </div>

      {pois.length === 0 ? (
        <div className="empty-state"><p className="muted">Tài khoản chưa có địa điểm để quản lý thực đơn.</p></div>
      ) : (
        <>
          <div className="owner-menu-management__toolbar">
            <label className="field">
              <span className="field__label">Địa điểm</span>
              <select
                className="input"
                value={selectedPoiId}
                disabled={busy}
                onChange={(event) => {
                  if (dirty && !window.confirm('Bỏ bản đề xuất chưa gửi để chuyển địa điểm?')) return
                  setDangTai(true)
                  setBaseVersion('')
                  setThongBao('')
                  setLoi('')
                  setMenus([])
                  setPoiId(event.target.value)
                }}
              >
                {pois.map((poi) => <option value={poi.id} key={poi.id}>{poi.name}</option>)}
              </select>
            </label>
            <button className="btn btn--secondary" type="button" onClick={() => void taoMenu()} disabled={busy || dangTai || !baseVersion || loadedPoiId !== selectedPoiId || menus.length >= 20}>
              Tạo thực đơn
            </button>
          </div>

          {loi && <div className="notice notice--error mt" role="alert">{loi}</div>}
          {thongBao && <div className="notice notice--ok mt" role="status">{thongBao}</div>}

          <div className="row mt">
            <button className="btn btn--primary" type="button" onClick={() => void guiThucDon()}
              disabled={busy || dangTai || !baseVersion || !dirty || loadedPoiId !== selectedPoiId}>
              {busy ? 'Đang gửi…' : 'Gửi thực đơn chờ duyệt'}
            </button>
            <button className="btn btn--secondary" type="button" disabled={busy} onClick={() => {
              if (dirty && !window.confirm('Bỏ bản đề xuất chưa gửi và tải lại thực đơn đã duyệt?')) return
              setDangTai(true); setBaseVersion(''); setLoi(''); setThongBao(''); setReload((value) => value + 1)
            }}>Tải lại thực đơn đã duyệt</button>
          </div>
          <fieldset disabled={busy || !baseVersion || loadedPoiId !== selectedPoiId} style={{ border: 0, padding: 0, minWidth: 0 }}>
          {dangTai ? (
            <div className="empty-state"><p className="muted">Đang tải thực đơn…</p></div>
          ) : menus.length === 0 ? (
            <div className="empty-state"><p className="muted">Địa điểm này chưa có thực đơn. Tạo thực đơn để bắt đầu thêm món.</p></div>
          ) : (
            <div className="owner-menu-management__menus">
              {menus.map((menu) => (
                <section className="owner-menu-card" key={menu.id}>
                  <div className="spread">
                    <div>
                      <label className="field">Tên thực đơn
                        <input className="input" value={menu.name} maxLength={200} onChange={(event) => {
                          setMenus((all) => all.map((value) => value.id === menu.id ? { ...value, name: event.target.value } : value)); setDirty(true)
                        }} />
                      </label>
                      <label className="field">Mô tả thực đơn
                        <textarea className="input" value={menu.description ?? ''} maxLength={5000} onChange={(event) => {
                          setMenus((all) => all.map((value) => value.id === menu.id ? { ...value, description: event.target.value } : value)); setDirty(true)
                        }} />
                      </label>
                      <label><input type="checkbox" checked={menu.is_active} onChange={(event) => {
                        setMenus((all) => all.map((value) => value.id === menu.id ? { ...value, is_active: event.target.checked } : value)); setDirty(true)
                      }} /> Hiển thị thực đơn sau khi duyệt</label>
                      <button className="btn btn--danger btn--sm" type="button" onClick={() => {
                        if (!window.confirm('Xóa thực đơn và các món khỏi bản đề xuất?')) return
                        setMenus((all) => all.filter((value) => value.id !== menu.id))
                        setDrafts((all) => { const next = { ...all }; delete next[menu.id]; return next })
                        setEditing((all) => Object.fromEntries(Object.entries(all).filter(([id]) => !menu.items.some((item) => item.id === id))))
                        setDirty(true)
                      }}>Xóa thực đơn</button>
                      {menu.description && <p className="muted">{menu.description}</p>}
                    </div>
                    <span className={`badge badge--${menu.is_active ? 'ok' : 'neutral'}`}>
                      {menu.is_active ? 'Đề xuất hiển thị' : 'Đề xuất ẩn'}
                    </span>
                  </div>

                  {menu.items.length > 0 && (
                    <div className="owner-menu-card__items">
                      {menu.items.map((item) => {
                        const draft = editing[item.id]
                        return (
                          <article className="owner-menu-item" key={item.id}>
                            {draft ? (
                              <div className="owner-menu-item__edit">
                                <input className="input" aria-label="Tên món" value={draft.name} onChange={(event) => setEditing((all) => ({ ...all, [item.id]: { ...draft, name: event.target.value } }))} />
                                <textarea className="input textarea" aria-label="Mô tả món" rows={2} value={draft.description} onChange={(event) => setEditing((all) => ({ ...all, [item.id]: { ...draft, description: event.target.value } }))} />
                                <div className="form-grid-2">
                                  <input className="input" aria-label="Giá món" type="number" min="0" step="0.01" value={draft.price} onChange={(event) => setEditing((all) => ({ ...all, [item.id]: { ...draft, price: event.target.value } }))} />
                                  <input className="input" aria-label="Ảnh món" type="url" placeholder="URL hình ảnh" value={draft.image_url} onChange={(event) => setEditing((all) => ({ ...all, [item.id]: { ...draft, image_url: event.target.value } }))} />
                                </div>
                                <label className="owner-menu-item__availability">
                                  <input type="checkbox" checked={draft.is_available} onChange={(event) => setEditing((all) => ({ ...all, [item.id]: { ...draft, is_available: event.target.checked } }))} />
                                  Đang phục vụ
                                </label>
                                <div className="row">
                                  <button className="btn btn--primary btn--sm" type="button" onClick={() => void luuMon(menu.id, draft, item.id)}>Lưu</button>
                                  <button className="btn btn--secondary btn--sm" type="button" onClick={() => setEditing((all) => { const next = { ...all }; delete next[item.id]; return next })}>Hủy</button>
                                </div>
                              </div>
                            ) : (
                              <>
                                <div className="owner-menu-item__details">
                                  {item.image_url && layUrlAnh(item.image_url) && (
                                    <img {...{ src: layUrlAnh(item.image_url) }} alt="" loading="lazy" />
                                  )}
                                  <div>
                                    <strong>{item.name}</strong>
                                    <p>{item.description || 'Chưa có mô tả.'}</p>
                                    <span>{item.price === null ? 'Chưa đặt giá' : `${new Intl.NumberFormat('vi-VN').format(item.price)} ${item.currency_code}`}</span>
                                  </div>
                                </div>
                                <div className="owner-menu-item__actions">
                                  <span className={`badge badge--${item.is_available ? 'ok' : 'neutral'}`}>{item.is_available ? 'Đang phục vụ' : 'Tạm hết'}</span>
                                  <button className="btn btn--secondary btn--sm" type="button" onClick={() => setEditing((all) => ({ ...all, [item.id]: {
                                    name: item.name,
                                    description: item.description ?? '',
                                    price: item.price === null ? '' : String(item.price),
                                    image_url: item.image_url ?? '',
                                    is_available: item.is_available,
                                  } }))}>Sửa</button>
                                  <button className="btn btn--danger btn--sm" type="button" onClick={() => void xoaMon(menu.id, item.id)}>Xóa</button>
                                </div>
                              </>
                            )}
                          </article>
                        )
                      })}
                    </div>
                  )}

                  <form
                    className="owner-menu-item__new"
                    onSubmit={(event) => {
                      event.preventDefault()
                      void luuMon(menu.id, drafts[menu.id] ?? EMPTY_DRAFT)
                    }}
                  >
                    <h4>Thêm món ăn</h4>
                    <div className="form-grid-2">
                      <input className="input" aria-label="Tên món mới" placeholder="Tên món *" required value={(drafts[menu.id] ?? EMPTY_DRAFT).name} onChange={(event) => setDrafts((all) => ({ ...all, [menu.id]: { ...EMPTY_DRAFT, ...all[menu.id], name: event.target.value } }))} />
                      <input className="input" aria-label="Giá món mới" type="number" min="0" step="0.01" placeholder="Giá (VND)" value={(drafts[menu.id] ?? EMPTY_DRAFT).price} onChange={(event) => setDrafts((all) => ({ ...all, [menu.id]: { ...EMPTY_DRAFT, ...all[menu.id], price: event.target.value } }))} />
                    </div>
                    <textarea className="input textarea" aria-label="Mô tả món mới" rows={2} placeholder="Mô tả món" value={(drafts[menu.id] ?? EMPTY_DRAFT).description} onChange={(event) => setDrafts((all) => ({ ...all, [menu.id]: { ...EMPTY_DRAFT, ...all[menu.id], description: event.target.value } }))} />
                    <input className="input" aria-label="Ảnh món mới" type="url" placeholder="URL hình ảnh (tùy chọn)" value={(drafts[menu.id] ?? EMPTY_DRAFT).image_url} onChange={(event) => setDrafts((all) => ({ ...all, [menu.id]: { ...EMPTY_DRAFT, ...all[menu.id], image_url: event.target.value } }))} />
                    <button className="btn btn--primary btn--sm" type="submit" disabled={menu.items.length >= 100}>Thêm món</button>
                    <button className="btn btn--secondary btn--sm" type="button" onClick={() => setDrafts((all) => ({ ...all, [menu.id]: EMPTY_DRAFT }))}>Hủy món đang nhập</button>
                  </form>
                </section>
              ))}
            </div>
          )}
          </fieldset>
        </>
      )}
    </section>
  )
}
