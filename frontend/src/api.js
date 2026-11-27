import axios from 'axios'

const api = axios.create({ baseURL: import.meta.env.VITE_API_BASE || '' })

api.interceptors.request.use((cfg) => {
  const token = localStorage.getItem('h101_token')
  if (token) cfg.headers.Authorization = `Bearer ${token}`
  return cfg
})

api.interceptors.response.use(
  (r) => r,
  (err) => {
    if (err.response?.status === 401 && !location.pathname.startsWith('/login')) {
      localStorage.removeItem('h101_token')
      location.hash = '#/login'
    }
    return Promise.reject(err)
  }
)

export function errText(e) {
  const d = e?.response?.data?.detail
  if (!d) return e?.message || '请求失败'
  if (typeof d === 'string') return d
  return d.message || JSON.stringify(d)
}

export function errDetail(e) {
  const d = e?.response?.data?.detail
  return d && typeof d === 'object' ? d : null
}

export default api
