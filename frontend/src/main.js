import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import App from './App.vue'
import { auth } from './api'
import './style.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: () => import('./views/Login.vue'), meta: { public: true } },
    { path: '/', redirect: '/choose' },
    { path: '/choose', component: () => import('./views/Choose.vue'), meta: { bare: true } },
    // HSE AI: a separate module with its own pages, menu and data
    { path: '/hse', redirect: '/hse/dashboard' },
    { path: '/hse/dashboard', component: () => import('./views/hse/HseDashboard.vue') },
    { path: '/hse/present', component: () => import('./views/hse/HsePresent.vue') },
    { path: '/hse/scorecard', component: () => import('./views/hse/HseScorecard.vue') },
    { path: '/hse/photos', component: () => import('./views/hse/HsePhotos.vue') },
    { path: '/hse/test', component: () => import('./views/hse/HseTest.vue') },
    { path: '/hse/register', component: () => import('./views/hse/HseRegister.vue') },
    { path: '/hse/review', redirect: '/hse/photos' },
    { path: '/hse/training', redirect: '/hse/dashboard' },
    { path: '/hse/workers', redirect: '/hse/register' },
    { path: '/hse/whatsapp', component: () => import('./views/hse/HseWhatsApp.vue') },
    { path: '/dashboard', component: () => import('./views/Dashboard.vue') },
    { path: '/detect', component: () => import('./views/Detect.vue') },
    { path: '/register', component: () => import('./views/Register.vue') },
    { path: '/whatsapp', component: () => import('./views/WhatsApp.vue') },
    { path: '/chats', component: () => import('./views/Chats.vue') },
    { path: '/requests', component: () => import('./views/Requests.vue') },
    { path: '/group', redirect: '/dashboard' },              // group photos moved to HSE AI
    { path: '/attendance', component: () => import('./views/Attendance.vue') },
    { path: '/missing', component: () => import('./views/Missing.vue') },
    { path: '/contacts', component: () => import('./views/Contacts.vue') },
    { path: '/ppe', redirect: '/dashboard' },                // PPE moved to HSE AI
    { path: '/settings', component: () => import('./views/Settings.vue') },
    { path: '/:pathMatch(.*)*', redirect: '/choose' },
  ],
})
router.beforeEach((to) => {
  if (!to.meta.public && !auth.token) return '/login'
  if (to.path === '/login' && auth.token) return '/choose'
})

createApp(App).use(router).mount('#app')
