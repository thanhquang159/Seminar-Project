import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import OwnerMenuManagement from './OwnerMenuManagement'

const mocks = vi.hoisted(() => ({ api: vi.fn(), apiText: vi.fn() }))
vi.mock('./api', () => mocks)
Object.defineProperty(globalThis, 'IS_REACT_ACT_ENVIRONMENT', { configurable: true, value: true })
let dom: HTMLDivElement
let root: Root
const initial = { base_version: 'a'.repeat(64), menus: [{
  id: 'menu-1', name: 'Menu chính', description: null, is_active: true, items: [{
    id: 'item-1', name: 'Bánh mì', description: 'Thịt nướng', price: '25000.00',
    currency_code: 'VND', image_url: null, is_available: true, sort_order: 0,
  }],
}] }
beforeEach(() => {
  mocks.api.mockReset().mockResolvedValue(initial)
  mocks.apiText.mockReset().mockResolvedValue(new Response('{}', { status: 201 }))
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  dom = document.createElement('div'); document.body.appendChild(dom); root = createRoot(dom)
})
afterEach(() => { act(() => root.unmount()); dom.remove(); vi.restoreAllMocks() })
async function render() {
  await act(async () => root.render(<OwnerMenuManagement pois={[{ id: 'poi-1', name: 'Quán 1' }, { id: 'poi-2', name: 'Quán 2' }]} />))
}
function button(label: string) { return [...dom.querySelectorAll('button')].find((b) => b.textContent?.trim() === label)! }
function input(label: string, value: string) {
  const node = dom.querySelector<HTMLInputElement>(`[aria-label="${label}"]`)!
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(node, value)
    node.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
async function editPrice() {
  await act(async () => button('Sửa').click())
  input('Giá món', '32000.50')
  await act(async () => button('Lưu').click())
}

describe('Đề xuất thực đơn của Owner', () => {
  it('sửa bản nháp không gọi API ghi; chỉ gửi snapshot khi bấm gửi duyệt', async () => {
    await render()
    expect(button('Gửi thực đơn chờ duyệt').disabled).toBe(true)
    await editPrice()
    expect(mocks.apiText).not.toHaveBeenCalled()
    await act(async () => button('Gửi thực đơn chờ duyệt').click())
    expect(mocks.apiText).toHaveBeenCalledOnce()
    const [path, options] = mocks.apiText.mock.calls[0]
    expect(path).toBe('/owner/pois/poi-1/menu-submissions')
    expect(JSON.parse(options.body)).toMatchObject({ base_version: initial.base_version,
      menus: [{ id: 'menu-1', items: [{ id: 'item-1', price: 32000.5, is_available: true }] }],
    })
    expect(dom.querySelector('[role="status"]')?.textContent).toContain('chờ Admin duyệt')
    expect(button('Gửi thực đơn chờ duyệt').disabled).toBe(true)
  })
  it('xóa món chỉ nằm trong đề xuất, không gọi DELETE trực tiếp', async () => {
    await render()
    await act(async () => button('Xóa').click())
    expect(mocks.apiText).not.toHaveBeenCalled()
    await act(async () => button('Gửi thực đơn chờ duyệt').click())
    expect(JSON.parse(mocks.apiText.mock.calls[0][1].body).menus[0].items).toEqual([])
  })
  it('hiển thị lý do xung đột và giữ bản nháp để chỉnh sửa', async () => {
    mocks.apiText.mockResolvedValue(new Response(JSON.stringify({ detail: 'Đã có đề xuất thực đơn chờ duyệt.' }), { status: 409 }))
    await render(); await editPrice()
    await act(async () => button('Gửi thực đơn chờ duyệt').click())
    expect(dom.querySelector('[role="alert"]')?.textContent).toContain('Đã có đề xuất')
    expect(button('Gửi thực đơn chờ duyệt').disabled).toBe(false)
    expect(dom.textContent).toContain('32.000,5')
  })
  it('chặn gửi khi còn món chưa lưu và chặn giá âm', async () => {
    await render(); await editPrice()
    input('Tên món mới', 'Trà')
    await act(async () => button('Gửi thực đơn chờ duyệt').click())
    expect(dom.querySelector('[role="alert"]')?.textContent).toContain('lưu hoặc hủy')
    await act(async () => button('Sửa').click())
    input('Giá món', '-1')
    await act(async () => button('Lưu').click())
    expect(dom.querySelector('[role="alert"]')?.textContent).toContain('không âm')
    expect(mocks.apiText).not.toHaveBeenCalled()
  })
  it('chuyển quán không mang bản nháp của quán trước sang quán sau', async () => {
    await render(); await editPrice()
    mocks.api.mockResolvedValue({ base_version: 'b'.repeat(64), menus: [] })
    await act(async () => {
      const select = dom.querySelector('select')!
      select.value = 'poi-2'
      select.dispatchEvent(new Event('change', { bubbles: true }))
    })
    expect(mocks.api).toHaveBeenLastCalledWith('/owner/pois/poi-2/menu-draft')
    expect(button('Gửi thực đơn chờ duyệt').disabled).toBe(true)
    expect(dom.textContent).not.toContain('Bánh mì')
    expect(mocks.apiText).not.toHaveBeenCalled()
  })
  it('tạo thực đơn mới chỉ gửi mã rỗng và giữ món mới trong đề xuất', async () => {
    mocks.api.mockResolvedValue({ base_version: initial.base_version, menus: [] })
    await render()
    await act(async () => button('Tạo thực đơn').click())
    input('Tên món mới', 'Trà'); input('Giá món mới', '10000')
    await act(async () => dom.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })))
    expect(mocks.apiText).not.toHaveBeenCalled()
    await act(async () => button('Gửi thực đơn chờ duyệt').click())
    expect(JSON.parse(mocks.apiText.mock.calls[0][1].body).menus).toMatchObject([
      { id: null, items: [{ id: null, name: 'Trà', price: 10000 }] },
    ])
  })
})
