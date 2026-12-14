import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MapView from './MapView'

Object.defineProperty(globalThis, 'IS_REACT_ACT_ENVIRONMENT', {
  configurable: true,
  value: true,
})

const mocks = vi.hoisted(() => {
  const flyTo = vi.fn()
  return {
    flyTo,
    map: {
      on: vi.fn(),
      addControl: vi.fn(),
      setStyle: vi.fn(),
      jumpTo: vi.fn(),
      remove: vi.fn(),
      getZoom: vi.fn(() => 14.5),
      flyTo,
    },
  }
})

vi.mock('maplibre-gl', () => ({
  setWorkerUrl: vi.fn(),
  Map: vi.fn(function MapMock() {
    return mocks.map
  }),
  Marker: vi.fn(),
  NavigationControl: vi.fn(),
}))
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}))
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: 'worker-url' }))
vi.mock('../stores/poiStore', () => ({
  usePoiStore: (select: (state: { lang: string }) => unknown) => select({ lang: 'vi' }),
}))
vi.mock('../i18n/bundles', () => ({
  useUiBundle: () => ({ t: (key: string) => key }),
}))

let goc: HTMLDivElement | null = null
let root: Root | null = null

afterEach(() => {
  if (root !== null) {
    act(() => root!.unmount())
    root = null
  }
  goc?.remove()
  goc = null
  mocks.flyTo.mockClear()
})

describe('MapView', () => {
  it('re-centers the map on the latest user position when requested', () => {
    goc = document.createElement('div')
    document.body.appendChild(goc)
    root = createRoot(goc)
    act(() => {
      root!.render(
        <MapView
          pois={[]}
          selectedId={null}
          onSelect={() => {}}
          viTri={{ lat: 10.7569, lng: 106.7641 }}
        />,
      )
    })

    const button = goc.querySelector<HTMLButtonElement>('[aria-label="map_your_location"]')
    expect(button).not.toBeNull()
    act(() => button!.click())

    expect(mocks.flyTo).toHaveBeenCalledWith({
      center: [106.7641, 10.7569],
      zoom: 16,
      duration: 700,
      essential: true,
    })
  })
})
