import { useCallback, useEffect, useRef, useState } from 'react'
import { api, apiText } from './api'
import { layUrlAnh } from '../components/imageUtils'

interface Localization {
  lang: string
  name: string
  description: string | null
  audio_url: string | null
  audio_status: string | null
}

interface PoiLocalizations {
  localizations: Localization[]
}

interface AudioTask {
  task_id: string
  poi_id: string
  poi_name: string
  lang: string
  status: string
  progress: number
  loi: string | null
  updated_at: string | null
}

const LANGUAGES = [
  { code: 'vi', label: 'Tiếng Việt' },
  { code: 'en', label: 'English' },
  { code: 'zh', label: '中文' },
  { code: 'ja', label: '日本語' },
  { code: 'ko', label: '한국어' },
]

const TASK_STATUS: Record<string, string> = {
  queued: 'Đang chờ',
  running: 'Đang xử lý',
  done: 'Hoàn tất',
  error: 'Lỗi',
  paused: 'Tạm dừng',
  canceled: 'Đã hủy',
}

async function thongBaoLoi(response: Response): Promise<string> {
  const payload: unknown = await response.json().catch(() => null)
  if (typeof payload === 'object' && payload !== null && 'detail' in payload) {
    const detail = payload.detail
    if (typeof detail === 'string') return detail
  }
  return `Yêu cầu thất bại (HTTP ${response.status}).`
}

function thongBaoLoiTu(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback
}

export default function OwnerAudioManagement({
  pois,
}: {
  pois: { id: string; name: string }[]
}) {
  const [poiId, setPoiId] = useState(pois[0]?.id ?? '')
  const [lang, setLang] = useState('en')
  const [data, setData] = useState<PoiLocalizations | null>(null)
  const [tasks, setTasks] = useState<AudioTask[]>([])
  const [taskScope, setTaskScope] = useState<'selected' | 'all'>('selected')
  const [loadingLocalization, setLoadingLocalization] = useState(Boolean(pois[0]?.id))
  const [loadingTasks, setLoadingTasks] = useState(true)
  const [showTextPreview, setShowTextPreview] = useState(false)
  const [audioPreviewUrl, setAudioPreviewUrl] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState<'preview' | 'create' | string | null>(null)
  const audioPreviewRef = useRef('')

  const taiTasks = useCallback(async () => {
    try {
      setTasks(await api<AudioTask[]>('/owner/audio/tasks'))
    } catch (loadError) {
      setError(thongBaoLoiTu(loadError, 'Không tải được trạng thái tác vụ audio.'))
    } finally {
      setLoadingTasks(false)
    }
  }, [])

  useEffect(() => {
    let active = true
    if (!poiId) return
    api<PoiLocalizations>(`/owner/pois/${poiId}/localizations`)
      .then((result) => {
        if (active) setData(result)
      })
      .catch((loadError: unknown) => {
        if (active) setError(thongBaoLoiTu(loadError, 'Không tải được nội dung bản dịch.'))
      })
      .finally(() => {
        if (active) setLoadingLocalization(false)
      })
    const interval = window.setInterval(() => {
      api<PoiLocalizations>(`/owner/pois/${poiId}/localizations`)
        .then((result) => {
          if (active) setData(result)
        })
        .catch((loadError: unknown) => {
          if (active) setError(thongBaoLoiTu(loadError, 'Không tải được nội dung bản dịch.'))
        })
    }, 5000)
    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [poiId])

  useEffect(() => {
    let active = true
    const loadTasks = () => {
      api<AudioTask[]>('/owner/audio/tasks')
        .then((result) => {
          if (active) setTasks(result)
        })
        .catch((loadError: unknown) => {
          if (active) setError(thongBaoLoiTu(loadError, 'Không tải được trạng thái tác vụ audio.'))
        })
        .finally(() => {
          if (active) setLoadingTasks(false)
        })
    }
    loadTasks()
    const interval = window.setInterval(loadTasks, 5000)
    return () => {
      active = false
      window.clearInterval(interval)
    }
  }, [])

  useEffect(() => () => {
    if (audioPreviewRef.current) URL.revokeObjectURL(audioPreviewRef.current)
  }, [])

  const selectedLocalization = data?.localizations.find((item) => item.lang === lang)
  const textToSpeak = (selectedLocalization?.description ?? '').trim()
    || (selectedLocalization?.name ?? '').trim()
  const selectedTask = tasks.find((task) => task.poi_id === poiId && task.lang === lang)
  const hasActiveTask = tasks.some((task) =>
    task.poi_id === poiId
    && task.lang === lang
    && ['queued', 'running', 'paused'].includes(task.status),
  )
  const visibleTasks = taskScope === 'all'
    ? tasks
    : tasks.filter((task) => task.poi_id === poiId)
  const selectedPoiName = pois.find((poi) => poi.id === poiId)?.name

  const xoaAudioPreview = () => {
    if (audioPreviewRef.current) URL.revokeObjectURL(audioPreviewRef.current)
    audioPreviewRef.current = ''
    setAudioPreviewUrl('')
  }

  const xemTruocNoiDung = () => {
    setShowTextPreview((visible) => !visible)
    setError('')
  }

  const xemTruocAudio = async () => {
    if (!textToSpeak) {
      setError('Ngôn ngữ này chưa có nội dung để đọc.')
      return
    }
    setError('')
    setMessage('')
    setBusy('preview')
    xoaAudioPreview()
    try {
      const response = await apiText('/audio/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: textToSpeak, lang }),
      })
      if (!response.ok) throw new Error(await thongBaoLoi(response))
      const url = URL.createObjectURL(await response.blob())
      audioPreviewRef.current = url
      setAudioPreviewUrl(url)
    } catch (previewError) {
      setError(thongBaoLoiTu(previewError, 'Không thể tạo preview audio.'))
    } finally {
      setBusy(null)
    }
  }

  const taoTask = async () => {
    if (!poiId) return
    setError('')
    setMessage('')
    setBusy('create')
    try {
      await api<{ task_id: string }>(`/owner/pois/${poiId}/audio-tasks`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ lang }),
      })
      setMessage('Đã tạo tác vụ TTS. Trạng thái sẽ tự cập nhật.')
      await taiTasks()
    } catch (taskError) {
      setError(thongBaoLoiTu(taskError, 'Không thể tạo tác vụ TTS.'))
    } finally {
      setBusy(null)
    }
  }

  const thuLai = async (task: AudioTask) => {
    setError('')
    setMessage('')
    setBusy(task.task_id)
    try {
      await api(`/owner/audio/tasks/${task.task_id}/retry`, { method: 'POST' })
      setMessage(`Đã tạo tác vụ thử lại cho ${task.poi_name} · ${task.lang.toUpperCase()}.`)
      await taiTasks()
    } catch (retryError) {
      setError(thongBaoLoiTu(retryError, 'Không thể thử lại tác vụ TTS.'))
    } finally {
      setBusy(null)
    }
  }

  const selectedLanguage = LANGUAGES.find((item) => item.code === lang)?.label ?? lang
  const storedAudioUrl = selectedLocalization?.audio_url
    ? layUrlAnh(selectedLocalization.audio_url)
    : ''

  return (
    <section className="card dashboard-content-card owner-audio">
      <div className="section-header">
        <div>
          <h2 className="card__title">Tạo và xem trước Audio</h2>
          <p className="card__subtitle">Tạo tác vụ TTS từ bản dịch, nghe thử và theo dõi tiến độ.</p>
        </div>
        <span className="badge badge--neutral">{tasks.length} tác vụ</span>
      </div>

      {pois.length === 0 ? (
        <div className="empty-state">
          <p className="muted">Tài khoản chưa có địa điểm để tạo audio.</p>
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
                  setPoiId(event.target.value)
                  setData(null)
                  setLoadingLocalization(true)
                  setError('')
                  setMessage('')
                  setShowTextPreview(false)
                  xoaAudioPreview()
                }}
              >
                {pois.map((poi) => <option value={poi.id} key={poi.id}>{poi.name}</option>)}
              </select>
            </label>
            <label className="field">
              <span className="field__label">Ngôn ngữ</span>
              <select
                className="input"
                value={lang}
                onChange={(event) => {
                  setLang(event.target.value)
                  setError('')
                  setMessage('')
                  setShowTextPreview(false)
                  xoaAudioPreview()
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

          {loadingLocalization ? (
            <div className="empty-state"><p className="muted">Đang tải nội dung…</p></div>
          ) : selectedLocalization ? (
            <>
              <div className="owner-localization__comparison">
                <article>
                  <h3>Nội dung sẽ đọc · {selectedLanguage}</h3>
                  <strong>{selectedLocalization.name}</strong>
                  <p>{selectedLocalization.description || 'Chưa có mô tả.'}</p>
                </article>
                <article>
                  <h3>Trạng thái Audio · {selectedLanguage}</h3>
                  <span className={`badge badge--${selectedTask?.status === 'done' || selectedLocalization.audio_status === 'ready' ? 'ok' : selectedTask?.status === 'error' ? 'error' : 'neutral'}`}>
                    {selectedTask
                      ? TASK_STATUS[selectedTask.status] ?? selectedTask.status
                      : selectedLocalization.audio_status ?? 'Chưa tạo'}
                  </span>
                  {storedAudioUrl && <audio className="owner-audio__player mt" controls src={storedAudioUrl} />}
                </article>
              </div>

              <div className="button-group mt">
                <button className="btn btn--secondary" type="button" onClick={xemTruocNoiDung}>
                  {showTextPreview ? 'Ẩn preview nội dung' : 'Preview nội dung văn bản'}
                </button>
                <button
                  className="btn btn--secondary"
                  type="button"
                  disabled={busy !== null || !textToSpeak}
                  onClick={() => void xemTruocAudio()}
                >
                  {busy === 'preview' ? 'Đang tạo preview…' : 'Preview Audio'}
                </button>
                <button
                  className="btn btn--accent"
                  type="button"
                  disabled={busy !== null || !textToSpeak || Boolean(selectedLocalization.audio_url) || hasActiveTask}
                  onClick={() => void taoTask()}
                >
                  {busy === 'create'
                    ? 'Đang tạo task…'
                    : hasActiveTask
                      ? 'Tác vụ đang chạy'
                      : selectedLocalization.audio_url
                        ? 'Audio đã sẵn sàng'
                        : 'Tạo Audio Task'}
                </button>
              </div>

              {showTextPreview && (
                <section className="owner-localization__preview" aria-label="Preview nội dung văn bản">
                  <h3>Preview nội dung · {selectedLanguage}</h3>
                  <strong>{selectedLocalization.name}</strong>
                  <p>{selectedLocalization.description || 'Không có mô tả.'}</p>
                </section>
              )}
              {audioPreviewUrl && (
                <div className="owner-localization__preview">
                  <h3>Preview Audio · {selectedLanguage}</h3>
                  <audio className="owner-audio__player" controls autoPlay src={audioPreviewUrl}>
                    Trình duyệt không hỗ trợ phát audio.
                  </audio>
                </div>
              )}
            </>
          ) : (
            <div className="empty-state">
              <p className="muted">Chưa có bản dịch {selectedLanguage} cho địa điểm này. Hãy tạo bản dịch trước.</p>
            </div>
          )}

          <section className="owner-audio__tasks mt">
            <div className="section-header">
              <div>
                <h3 className="card__title">Tác vụ Audio của địa điểm bạn quản lý</h3>
                <p className="card__subtitle">Danh sách chỉ gồm tác vụ gắn với POI thuộc tài khoản của bạn.</p>
              </div>
              <span className="badge badge--neutral">{visibleTasks.length} tác vụ</span>
            </div>
            <div className="button-group mt" role="group" aria-label="Lọc tác vụ audio">
              <button
                className={`btn btn--sm ${taskScope === 'selected' ? 'btn--primary' : 'btn--secondary'}`}
                type="button"
                aria-pressed={taskScope === 'selected'}
                disabled={!poiId}
                onClick={() => setTaskScope('selected')}
              >
                Địa điểm đang chọn
              </button>
              <button
                className={`btn btn--sm ${taskScope === 'all' ? 'btn--primary' : 'btn--secondary'}`}
                type="button"
                aria-pressed={taskScope === 'all'}
                onClick={() => setTaskScope('all')}
              >
                Tất cả địa điểm của tôi
              </button>
            </div>
            <p className="owner-audio__task-refresh">Trạng thái tự cập nhật mỗi 5 giây.</p>
            {loadingTasks ? (
              <div className="empty-state"><p className="muted">Đang tải tác vụ…</p></div>
            ) : visibleTasks.length === 0 ? (
              <div className="empty-state">
                <p className="muted">
                  {tasks.length === 0
                    ? 'Chưa có tác vụ audio cho các POI của bạn.'
                    : `Chưa có tác vụ audio cho ${selectedPoiName ?? 'địa điểm đang chọn'}.`}
                </p>
                {taskScope === 'selected' && tasks.length > 0 && (
                  <button
                    className="btn btn--sm btn--secondary mt"
                    type="button"
                    onClick={() => setTaskScope('all')}
                  >
                    Xem tác vụ ở địa điểm khác
                  </button>
                )}
              </div>
            ) : (
              <ul className="audio-task-list mt">
                {visibleTasks.map((task) => {
                  const anotherTaskIsActive = tasks.some((otherTask) =>
                    otherTask.task_id !== task.task_id
                    && otherTask.poi_id === task.poi_id
                    && otherTask.lang === task.lang
                    && ['queued', 'running', 'paused'].includes(otherTask.status),
                  )
                  return (
                    <li className="audio-task-item" key={task.task_id}>
                      <div className="spread">
                        <div className="audio-task-meta">
                          <div>
                            <strong className="audio-task-title">{task.poi_name}</strong>
                            <div className="row mt">
                              <span className="badge badge--neutral">{task.lang.toUpperCase()}</span>
                              <span className={`badge badge--${task.status === 'done' ? 'ok' : task.status === 'error' ? 'error' : 'warn'}`}>
                                {TASK_STATUS[task.status] ?? task.status} · {task.progress}%
                              </span>
                            </div>
                            <small className="owner-audio__task-updated">
                              {task.updated_at
                                ? `Cập nhật ${new Date(task.updated_at).toLocaleString('vi-VN')}`
                                : 'Chưa có thời gian cập nhật'}
                            </small>
                          </div>
                        </div>
                        {task.status === 'error' && (
                          <button
                            className="btn btn--sm btn--secondary"
                            type="button"
                            disabled={busy !== null || anotherTaskIsActive}
                            title={anotherTaskIsActive ? 'Đã có tác vụ khác cho POI và ngôn ngữ này đang chạy.' : undefined}
                            onClick={() => void thuLai(task)}
                          >
                            {busy === task.task_id
                              ? 'Đang thử lại…'
                              : anotherTaskIsActive
                                ? 'Đang có tác vụ chạy'
                                : 'Thử lại TTS'}
                          </button>
                        )}
                      </div>
                      <div
                        className="progress mt"
                        role="progressbar"
                        aria-label={`Tiến độ audio ${task.poi_name}`}
                        aria-valuenow={task.progress}
                        aria-valuemin={0}
                        aria-valuemax={100}
                      >
                        <div
                          className={`progress__bar${task.status === 'done' ? ' progress__bar--success' : ''}`}
                          style={{ width: `${task.progress}%` }}
                        />
                      </div>
                      {task.loi && <p className="notice notice--error mt">{task.loi}</p>}
                    </li>
                  )
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </section>
  )
}
