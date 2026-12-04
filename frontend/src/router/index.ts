import { createRouter, createWebHistory } from 'vue-router'
import { getToken } from '../api/client'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/',
      component: () => import('../layouts/AppLayout.vue'),
      children: [
        { path: '', redirect: '/chat' },
        { path: 'chat', name: 'chat', component: () => import('../views/ChatView.vue'), meta: { label: '临床问答' } },
        { path: 'tasks', name: 'tasks', component: () => import('../views/TaskCenterView.vue'), meta: { label: '任务中心' } },
        { path: 'knowledge', name: 'knowledge', component: () => import('../components/KnowledgeBase.vue'), meta: { label: '知识库' } },
        { path: 'analysis', name: 'analysis', component: () => import('../components/AnalysisPanel.vue'), meta: { label: '数据分析' } },
        { path: 'archives', name: 'archives', component: () => import('../components/ArchivePanel.vue'), meta: { label: '档案分析' } },
        { path: 'approvals', name: 'approvals', component: () => import('../components/ApprovalsPanel.vue'), meta: { label: '审批中心' } },
        { path: 'traces', name: 'traces', component: () => import('../components/TraceViewer.vue'), meta: { label: '轨迹可视化' } },
        { path: 'operations', name: 'operations', component: () => import('../views/OperationsView.vue'), meta: { label: '运行监控' } },
      ],
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/chat',
    },
  ],
})

router.beforeEach((to) => {
  const authed = Boolean(getToken())
  if (!to.meta.public && !authed) {
    return { name: 'login', query: to.fullPath === '/' ? {} : { redirect: to.fullPath } }
  }
  if (to.name === 'login' && authed) {
    return { name: 'chat' }
  }
  return true
})

export default router
