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
    { path: '/dashboard', component: () => import('./pages/PlaceholderPage.vue'), meta: { title: 'Dashboard' } },
    { path: '/reports', component: () => import('./pages/PlaceholderPage.vue'), meta: { title: 'Evaluations' } },
    { path: '/tasks', component: () => import('./pages/PlaceholderPage.vue'), meta: { title: 'Tasks' } },
    { path: '/benchmarks', component: () => import('./pages/PlaceholderPage.vue'), meta: { title: 'Benchmarks' } },
    { path: '/:pathMatch(.*)*', component: () => import('./pages/PlaceholderPage.vue') },
  ],
})
createApp(App).use(router).mount('#app')
