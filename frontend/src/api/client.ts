export interface ApiAuthBridge {
  onUncertainWrite?: (path: string) => void
  onWrite?: (path: string) => void
  getCsrf: () => string | undefined
  onUnauthorized: (csrf: string) => void
}

let authBridge: ApiAuthBridge | null = null

export function configureApiAuth(bridge: ApiAuthBridge) {
  authBridge = bridge
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly kind = status === 409 ? 'conflict' : status === 422 || status === 400 ? 'input' : 'http',
  ) {
    super(message)
  }
}

const pending = new Map<string, Promise<unknown>>()

export function api<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  const csrf = authBridge?.getCsrf()
  if (method !== 'GET') {
    pending.clear()
    return request<T>(path, method, body, csrf, signal).finally(() => pending.clear())
  }
  // An individually cancellable request must never abort another consumer's read.
  if (signal) return request<T>(path, method, body, csrf, signal)
  const key = JSON.stringify([csrf, path])
  const existing = pending.get(key)
  if (existing) return existing as Promise<T>
  const promise = request<T>(path, method, body, csrf).finally(() => {
    if (pending.get(key) === promise) pending.delete(key)
  })
  pending.set(key, promise)
  return promise
}

async function request<T>(path: string, method: string, body: unknown, csrf?: string, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (method !== 'GET' && csrf) headers['X-CSRF-Token'] = csrf
  const controller = new AbortController()
  const timeout = path.startsWith('/backup') ? 120000 : method === 'GET' ? 15000 : 20000
  const handle = window.setTimeout(() => controller.abort(), timeout)
  const cancel = () => controller.abort()
  if (signal?.aborted) cancel()
  signal?.addEventListener('abort', cancel, { once: true })
  try {
    const response = await fetch(`/api${path}`, {
      method, headers, signal: controller.signal,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: 'no-store',
    })
    const result = await response.json().catch(error => {
      if (response.ok || controller.signal.aborted) throw error
      return {}
    })
    if (csrf && csrf !== authBridge?.getCsrf()) throw new ApiError('账号已切换', 0, 'cancelled')
    if (!response.ok) {
      if (response.status === 401 && csrf) authBridge?.onUnauthorized(csrf)
      if (response.status >= 500 && method !== 'GET' && csrf === authBridge?.getCsrf()) {
        authBridge?.onUncertainWrite?.(path)
      }
      throw new ApiError(typeof result?.detail === 'string' ? result.detail : '请求未完成，请重试', response.status)
    }
    if (method !== 'GET' && csrf && csrf === authBridge?.getCsrf()) authBridge?.onWrite?.(path)
    return result
  } catch (error) {
    if (error instanceof ApiError) throw error
    if (csrf && csrf === authBridge?.getCsrf() && method !== 'GET') authBridge?.onUncertainWrite?.(path)
    if (signal?.aborted) throw new ApiError('已取消请求', 0, 'cancelled')
    const suffix = method === 'GET' ? '请稍后重试' : '操作结果待确认，请刷新后核对'
    if (controller.signal.aborted) throw new ApiError('连接超时，' + suffix, 0, 'timeout')
    throw new ApiError('连接中断，' + suffix, 0, 'network')
  } finally {
    window.clearTimeout(handle)
    signal?.removeEventListener('abort', cancel)
  }
}
