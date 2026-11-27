import { createRouter, createWebHashHistory } from 'vue-router'
import { session } from './store.js'

const routes = [
  { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
  {
    path: '/',
    component: () => import('./AppLayout.vue'),
    children: [
      { path: '', redirect: '/dashboard' },
      { path: 'dashboard', component: () => import('./views/Dashboard.vue') },
      { path: 'permits', component: () => import('./views/Permits.vue') },
      { path: 'permits/:id', component: () => import('./views/PermitDetail.vue') },
      { path: 'field', component: () => import('./views/FieldBoard.vue') },
      { path: 'crew', component: () => import('./views/CrewBoard.vue') },
      { path: 'review', component: () => import('./views/ReviewBoard.vue') },
      { path: 'direction', component: () => import('./views/DirectionSwitch.vue') },
      { path: 'simulator', component: () => import('./views/Simulator.vue') },
    ],
  },
]

const router = createRouter({ history: createWebHashHistory(), routes })

router.beforeEach((to) => {
  if (!to.meta.public && !session.token) return '/login'
  if (to.path === '/login' && session.token) return '/dashboard'
})

export default router
