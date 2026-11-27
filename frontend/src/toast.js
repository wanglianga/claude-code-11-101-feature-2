import { reactive } from 'vue'

export const toasts = reactive([])
let seq = 1

export function toast(message, type = 'info', timeout = 4200) {
  const id = seq++
  toasts.push({ id, message, type })
  if (timeout) setTimeout(() => dismiss(id), timeout)
  return id
}

export function dismiss(id) {
  const i = toasts.findIndex((t) => t.id === id)
  if (i >= 0) toasts.splice(i, 1)
}

export async function withToast(promiseFactory, okMessage) {
  try {
    const r = await promiseFactory()
    if (okMessage) toast(okMessage, 'success')
    return r
  } catch (e) {
    const d = e?.response?.data?.detail
    const msg = typeof d === 'string' ? d : d?.message || e.message
    toast(msg || '操作失败', 'error', 7000)
    throw e
  }
}
