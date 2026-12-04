/** 会话状态：全局共享当前用户与角色，避免各页面重复请求 /me */
import { reactive } from 'vue'
import { api } from './api'

export const session = reactive({
  ready: false,
  username: '',
  role: '',
  isAdmin: false,
})

let pending = null

export async function loadSession(force = false) {
  if (session.ready && !force) return session
  if (pending) return pending
  pending = (async () => {
    try {
      const me = await api.me()
      session.username = me.username
      session.role = me.role || (me.is_admin ? 'admin' : 'viewer')
      session.isAdmin = session.role === 'admin'
    } catch {
      session.username = ''
      session.role = ''
      session.isAdmin = false
    } finally {
      session.ready = true
      pending = null
    }
    return session
  })()
  return pending
}

export function resetSession() {
  session.ready = false
  session.username = ''
  session.role = ''
  session.isAdmin = false
}

export function roleLabel(role) {
  return role === 'admin' ? '管理员' : role === 'viewer' ? '只读' : role
}
