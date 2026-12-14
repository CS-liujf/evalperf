import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import 'vfonts/FiraSans.css'
import 'vfonts/FiraCode.css'
import App from './App.vue'
import './style.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/performance' },
    { path: '/performance', component: () => import('./pages/performance/PerformancePage.vue') },
    { path: '/perf-report', component: () => import('./pages/performance/PerfReportPage.vue') },
    { path: '/perf-compare', component: () => import('./pages/performance/PerfComparePage.vue') },
    { path: '/reports', component: () => import('./pages/evaluations/EvaluationsPage.vue') },
    { path: '/reports/:runId/:modelId', component: () => import('./pages/evaluations/ReportDetailPage.vue') },
    { path: '/tasks', component: () => import('./pages/tasks/TasksPage.vue') },
    { path: '/benchmarks', component: () => import('./pages/benchmarks/BenchmarksPage.vue') },
    { path: '/:pathMatch(.*)*', component: () => import('./pages/PlaceholderPage.vue') },
  ],
})
createApp(App).use(router).mount('#app')
