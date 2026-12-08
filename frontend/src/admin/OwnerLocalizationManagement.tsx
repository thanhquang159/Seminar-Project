import { useEffect, useState } from 'react'
import { api } from './api'

interface Localization {
  lang: string
  name: string
  description: string
  audio_url: string | null
  audio_status: string | null
  updated_at: string | null
}

interface PoiLocalizations {
  poi_id: string
  source: {
    lang: string
    name: string
    description: string
  }
  localizations: Localization[]
}

interface TranslationDraft {
  lang: string
  name: string
  description: string
}

interface EditableLocalization {
  name: string
  description: string
}

const LANGUAGES = [
  { code: 'en', label: 'English' },
  { code: 'zh', label: '中文' },
  { code: 'ja', label: '日本語' },
  { code: 'ko', label: '한국어' },
]

export default function OwnerLocalizationManagement({
  pois,
}: {
  pois: { id: string; name: string }[]
}) {
  const [poiId, setPoiId] = useState(pois[0]?.id ?? '')
  const [targetLang, setTargetLang] = useState('en')
  const [data, setData] = useState<PoiLocalizations | null>(null)
  const [drafts, setDrafts] = useState<Record<string, EditableLocalization>>({})
  const [preview, setPreview] = useState<TranslationDraft | null>(null)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState<'preview' | 'translate' | 'save' | null>(null)
  const [loading, setLoading] = useState(Boolean(pois[0]?.id))
  const [refreshIndex, setRefreshIndex] = useState(0)

  useEffect(() => {
    if (!poiId) return
    let active = true
    api<PoiLocalizations>(`/owner/pois/${poiId}/localizations`)
      .then((result) => {
        if (active) setData(result)
      })
      .catch(() => {
        if (active) setError('Không tải được các phiên bản ngôn ngữ của địa điểm.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [poiId, refreshIndex])

  const xemTruoc = async () => {
    setError('')
    setMessage('')
    setBusy('preview')
    try {
      const result = await api<TranslationDraft>(
        `/owner/pois/${poiId}/localizations/preview`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ lang: targetLang }),
        },
      )
      setPreview(result)
    } catch {
      setError('Không thể xem trước bản dịch. Kiểm tra cấu hình DeepL rồi thử lại.')
    } finally {
      setBusy(null)
    }
  }

  const yeuCauDich = async () => {
    const existing = data?.localizations.find((item) => item.lang === targetLang)
    if (existing && !window.confirm('Bản dịch hiện tại sẽ được thay bằng bản dịch mới. Tiếp tục?')) {
      return
    }
    setError('')
    setMessage('')
    setBusy('translate')
    try {
      await api<Localization>(
        `/owner/pois/${poiId}/localizations/translate`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ lang: targetLang }),
        },
      )
      setMessage('Đã dịch và lưu phiên bản ngôn ngữ.')
      setPreview(null)
      setDrafts((current) => {
        const next = { ...current }
        delete next[targetLang]
        return next
      })
      setRefreshIndex((index) => index + 1)
    } catch {
      setError('Không dịch được nội dung. Bản dịch hiện tại vẫn được giữ nguyên.')
    } finally {
      setBusy(null)
    }
  }

  const luuBanDich = async () => {
    setError('')
    setMessage('')
    setBusy('save')
    try {
      await api<Localization>(`/owner/pois/${poiId}/localizations`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lang: targetLang, ...currentDraft }),
      })
      setMessage('Đã lưu phiên bản ngôn ngữ.')
      setPreview(null)
      setDrafts((current) => {
        const next = { ...current }
        delete next[targetLang]
        return next
      })
      setRefreshIndex((index) => index + 1)
    } catch {
      setError('Không lưu được bản dịch. Vui lòng kiểm tra nội dung và thử lại.')
    } finally {
      setBusy(null)
    }
  }

  const selectedLocalization = data?.localizations.find((item) => item.lang === targetLang)
  const currentDraft = drafts[targetLang] ?? {
    name: selectedLocalization?.name ?? '',
    description: selectedLocalization?.description ?? '',
  }
  const selectedLanguage = LANGUAGES.find((item) => item.code === targetLang)?.label ?? targetLang

  return (
    <section className="card dashboard-content-card owner-localization">
      <div className="section-header">
        <div>
          <h2 className="card__title">Nội dung đa ngôn ngữ</h2>
          <p className="card__subtitle">Xem, dịch và quản lý các phiên bản ngôn ngữ cho địa điểm của bạn.</p>
        </div>
        {data && (
          <span className="badge badge--neutral">
            {data.localizations.length} phiên bản
          </span>
        )}
      </div>

      {pois.length === 0 ? (
        <div className="empty-state">
          <p className="muted">Tài khoản chưa có địa điểm để quản lý bản dịch.</p>
        </div>
      ) : (
        <>
          <div className="owner-localization__toolbar">
            <label className="field">
              <span className="field__label">Địa điểm</span>
              <select
                className="input"
                value={poiId}
                onChange={(event) => {
                  setError('')
                  setMessage('')
                  setData(null)
                  setDrafts({})
                  setLoading(true)
                  setPoiId(event.target.value)
                }}
              >
                {pois.map((poi) => <option value={poi.id} key={poi.id}>{poi.name}</option>)}
              </select>
            </label>
            <label className="field">
              <span className="field__label">Ngôn ngữ đích</span>
              <select
                className="input"
                value={targetLang}
                onChange={(event) => {
                  setTargetLang(event.target.value)
                  setMessage('')
                  setPreview(null)
                }}
              >
                {LANGUAGES.map((language) => (
                  <option value={language.code} key={language.code}>{language.label}</option>
                ))}
              </select>
            </label>
          </div>

          {error && <div className="notice notice--error mt" role="alert">{error}</div>}
          {message && <div className="notice notice--ok mt" role="status">{message}</div>}
          <p className="owner-localization__privacy">
            Khi xem trước hoặc yêu cầu dịch, tên và mô tả nguồn sẽ được gửi tới DeepL.
          </p>

          {loading ? (
            <div className="empty-state"><p className="muted">Đang tải bản dịch…</p></div>
          ) : data ? (
            <>
              <div className="owner-localization__comparison">
                <article>
                  <h3>Nguồn · Tiếng Việt</h3>
                  <strong>{data.source.name}</strong>
                  <p>{data.source.description || 'Chưa có mô tả.'}</p>
                </article>
                <article>
                  <h3>Bản dịch · {selectedLanguage}</h3>
                  <strong>{currentDraft.name || 'Chưa có bản dịch'}</strong>
                  <p>{currentDraft.description || 'Chưa có mô tả.'}</p>
                  {selectedLocalization?.updated_at && (
                    <small>Cập nhật {new Date(selectedLocalization.updated_at).toLocaleString('vi-VN')}</small>
                  )}
                </article>
              </div>

              <div className="owner-localization__editor">
                <label className="field">
                  <span className="field__label">Tên địa điểm · {selectedLanguage}</span>
                  <input
                    className="input"
                    maxLength={200}
                    value={currentDraft.name}
                    onChange={(event) => setDrafts((current) => ({
                      ...current,
                      [targetLang]: {
                        ...(current[targetLang] ?? currentDraft),
                        name: event.target.value,
                      },
                    }))}
                  />
                </label>
                <label className="field">
                  <span className="field__label">Mô tả · {selectedLanguage}</span>
                  <textarea
                    className="input textarea"
                    rows={5}
                    maxLength={5000}
                    value={currentDraft.description}
                    onChange={(event) => setDrafts((current) => ({
                      ...current,
                      [targetLang]: {
                        ...(current[targetLang] ?? currentDraft),
                        description: event.target.value,
                      },
                    }))}
                  />
                </label>
              </div>

              <div className="button-group mt">
                <button
                  className="btn btn--secondary"
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void xemTruoc()}
                >
                  {busy === 'preview' ? 'Đang xem trước…' : 'Xem trước bản dịch'}
                </button>
                <button
                  className="btn btn--accent"
                  type="button"
                  disabled={busy !== null}
                  onClick={() => void yeuCauDich()}
                >
                  {busy === 'translate' ? 'Đang dịch…' : 'Yêu cầu dịch'}
                </button>
                <button
                  className="btn btn--primary"
                  type="button"
                  disabled={busy !== null || !currentDraft.name.trim()}
                  onClick={() => void luuBanDich()}
                >
                  {busy === 'save' ? 'Đang lưu…' : 'Lưu bản dịch'}
                </button>
              </div>

              {preview && (
                <section className="owner-localization__preview" aria-label="Bản dịch xem trước">
                  <h3>Preview Translation · {selectedLanguage}</h3>
                  <strong>{preview.name}</strong>
                  <p>{preview.description || 'Không có mô tả.'}</p>
                </section>
              )}
            </>
          ) : null}
        </>
      )}
    </section>
  )
}
