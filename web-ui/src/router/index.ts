import { createRouter, createWebHistory } from 'vue-router';
import { api } from '../api/client';
import AppLayout from '../layouts/AppLayout.vue';
import LoginView from '../views/LoginView.vue';
import DealsView from '../views/DealsView.vue';
import TasksAdminView from '../views/admin/TasksAdminView.vue';
import AccountsAdminView from '../views/admin/AccountsAdminView.vue';
import RiskAdminView from '../views/admin/RiskAdminView.vue';
import RunsAdminView from '../views/admin/RunsAdminView.vue';
import SettingsAdminView from '../views/admin/SettingsAdminView.vue';

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: LoginView, meta: { public: true } },
    {
      path: '/',
      component: AppLayout,
      redirect: '/deals',
      children: [
        { path: 'deals', component: DealsView },
        { path: 'admin/tasks', component: TasksAdminView },
        { path: 'admin/accounts', component: AccountsAdminView },
        { path: 'admin/risk', component: RiskAdminView },
        { path: 'admin/runs', component: RunsAdminView },
        { path: 'admin/settings', component: SettingsAdminView },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/deals' },
  ],
});

router.beforeEach(async (to) => {
  if (to.meta.public) return true;
  try {
    const st = await api.authStatus();
    if (!st.initialized || !st.authenticated) {
      return '/login';
    }
    return true;
  } catch {
    return '/login';
  }
});

export default router;
