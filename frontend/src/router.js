import { createRouter, createWebHistory } from 'vue-router'
import { api } from './api'
import { loadSession } from './session'

import Login from './views/Login.vue'
import Dashboard from './views/Dashboard.vue'
import Store from './views/Store.vue'
import MyServices from './views/MyServices.vue'
import Tasks from './views/Tasks.vue'
import Health from './views/Health.vue'
import Tuning from './views/Tuning.vue'
import Environment from './views/Environment.vue'
import Docker from './views/Docker.vue'

const routes = [
  { path: '/login', component: Login, meta: { public: true, title: '登录' } },

  // 所有登录用户可见
  { path: '/', component: Dashboard, meta: { title: '概览' } },
  { path: '/store', component: Store, meta: { title: '服务商店' } },
  { path: '/services', component: MyServices, meta: { title: '我的服务' } },

  // 仅管理员可见
  { path: '/tasks', component: Tasks, meta: { title: '任务中心', admin: true } },
  { path: '/health', component: Health, meta: { title: '自检与纳管', admin: true } },
  { path: '/env', component: Environment, meta: { title: '环境配置' } },
  { path: '/tuning', component: Tuning, meta: { title: '环境调优', admin: true } },
  { path: '/docker', component: Docker, meta: { title: 'Docker 环境', admin: true } },

  { path: '/:pathMatch(.*)*', redirect: '/' },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

router.beforeEach(async (to) => {
  if (to.meta.public) return true

  try {
    await api.me()
  } catch {
    return { path: '/login', query: { next: to.fullPath } }
  }

  const s = await loadSession()
  // 只读账号访问管理页时回落到商店，而不是抛 403 打断体验
  if (to.meta.admin && !s.isAdmin) {
    return { path: '/store', query: { denied: '1' } }
  }
  return true
})

export default router
