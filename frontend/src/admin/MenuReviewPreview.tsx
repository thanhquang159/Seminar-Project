import { layUrlAnh } from '../components/imageUtils'

export interface ReviewMenu {
  name?: string
  description?: string | null
  is_active?: boolean
  items?: {
    name: string
    description?: string | null
    price?: number | string | null
    currency_code?: string
    image_url?: string | null
    is_available?: boolean
    sort_order?: number
  }[]
}

export default function MenuReviewPreview({ title, menus }: { title: string; menus: ReviewMenu[] }) {
  return <div className="mt">
    <h4>{title}</h4>
    {menus.length === 0 && <p>Không có thực đơn (xóa toàn bộ nếu đây là bản đề xuất).</p>}
    {menus.map((menu, index) => <section key={index} className="mt-xs">
      <strong>{menu.name || 'Thực đơn'} · {menu.is_active === false ? 'Ẩn' : 'Hiển thị'}</strong>
      {menu.description && <p>{menu.description}</p>}
      {!menu.items?.length && <p>Chưa có món.</p>}
      <ul>{menu.items?.map((item, itemIndex) => <li key={itemIndex}>
        <strong>{item.name}</strong> · {item.price == null ? 'Chưa đặt giá'
          : `${new Intl.NumberFormat('vi-VN').format(Number(item.price))} ${item.currency_code ?? 'VND'}`}
        {' · '}{item.is_available === false ? 'Tạm hết' : 'Đang phục vụ'}
        {' · '}Thứ tự: {item.sort_order ?? itemIndex}
        {item.description && <p>{item.description}</p>}
        {item.image_url && layUrlAnh(item.image_url) && <img src={layUrlAnh(item.image_url)}
          alt={`Ảnh món ${item.name}`} loading="lazy" style={{ width: 100, height: 80, objectFit: 'cover' }} />}
      </li>)}</ul>
    </section>)}
  </div>
}
