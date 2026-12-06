<script setup lang="ts">
import { computed, ref } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import {
  Fish,
  ShoppingBag,
  ListChecks,
  Users,
  ShieldAlert,
  PlayCircle,
  Settings,
  LogOut,
  Menu,
  X,
} from 'lucide-vue-next';
import { api } from '../api/client';

const route = useRoute();
const router = useRouter();
const mobileAdminDrawer = ref(false);

const userNav = [{ to: '/deals', label: '逛好物', icon: ShoppingBag }];

const adminNav = [
  { to: '/admin/tasks', label: '监控任务', icon: ListChecks },
  { to: '/admin/accounts', label: '小号与账号池', icon: Users },
  { to: '/admin/risk', label: '黑名单与熔断', icon: ShieldAlert },
  { to: '/admin/runs', label: '扫描与日志', icon: PlayCircle },
  { to: '/admin/settings', label: '通知与配置', icon: Settings },
];

const isAdminRoute = computed(() => route.path.startsWith('/admin'));

async function handleLogout() {
  await api.authLogout();
  router.replace('/login');
}

function go(path: string) {
  mobileAdminDrawer.value = false;
  router.push(path);
}
</script>

<template>
  <div class="min-h-screen bg-stone-50 flex flex-col md:flex-row">
    <!-- Desktop Sidebar -->
    <aside class="hidden md:flex md:w-60 md:flex-col md:fixed md:inset-y-0 bg-white border-r border-stone-200/90 z-20">
      <div class="px-5 py-4 border-b border-stone-100 flex items-center gap-2.5">
        <div class="w-9 h-9 rounded-xl bg-amber-500 text-white flex items-center justify-center shadow-xs">
          <Fish class="w-5 h-5" />
        </div>
        <div>
          <div class="font-bold text-stone-900 leading-tight">Saltfish</div>
          <div class="text-[11px] text-stone-400">本地闲鱼捡漏工作台</div>
        </div>
      </div>

      <nav class="flex-1 px-3 py-4 space-y-5 overflow-y-auto">
        <div>
          <div class="px-3 mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-stone-400">
            用户使用端
          </div>
          <router-link
            v-for="item in userNav"
            :key="item.to"
            :to="item.to"
            class="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm font-medium transition"
            :class="
              route.path === item.to
                ? 'bg-amber-50 text-amber-900 border border-amber-200/80'
                : 'text-stone-600 hover:bg-stone-100'
            "
          >
            <component :is="item.icon" class="w-4 h-4" />
            <span>{{ item.label }}</span>
          </router-link>
        </div>

        <div>
          <div class="px-3 mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-stone-400">
            系统管理端
          </div>
          <div class="space-y-1">
            <router-link
              v-for="item in adminNav"
              :key="item.to"
              :to="item.to"
              class="flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-sm font-medium transition"
              :class="
                route.path === item.to
                  ? 'bg-stone-900 text-white shadow-xs'
                  : 'text-stone-600 hover:bg-stone-100'
              "
            >
              <component :is="item.icon" class="w-4 h-4" />
              <span>{{ item.label }}</span>
            </router-link>
          </div>
        </div>
      </nav>

      <div class="p-3 border-t border-stone-100">
        <button
          type="button"
          class="w-full flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium text-stone-500 hover:bg-stone-100 hover:text-stone-800 transition cursor-pointer"
          @click="handleLogout"
        >
          <LogOut class="w-4 h-4" />
          <span>退出登录</span>
        </button>
      </div>
    </aside>

    <!-- Mobile Top Header -->
    <header class="md:hidden sticky top-0 z-20 bg-white/95 backdrop-blur border-b border-stone-200 px-4 py-2.5 flex items-center justify-between">
      <div class="flex items-center gap-2">
        <div class="w-7 h-7 rounded-lg bg-amber-500 text-white flex items-center justify-center">
          <Fish class="w-4 h-4" />
        </div>
        <span class="font-bold text-sm text-stone-900">Saltfish 闲鱼工作台</span>
      </div>
      <div class="flex items-center gap-2">
        <span
          class="text-[11px] px-2 py-0.5 rounded-full font-medium"
          :class="isAdminRoute ? 'bg-stone-900 text-white' : 'bg-amber-100 text-amber-900'"
        >
          {{ isAdminRoute ? '管理端' : '逛好物' }}
        </span>
        <button
          type="button"
          class="p-1.5 rounded-lg text-stone-500 hover:bg-stone-100"
          title="退出登录"
          @click="handleLogout"
        >
          <LogOut class="w-4 h-4" />
        </button>
      </div>
    </header>

    <!-- Main Content -->
    <main class="flex-1 md:pl-60 pb-20 md:pb-8">
      <div class="max-w-7xl mx-auto px-3.5 sm:px-6 py-4 sm:py-6">
        <router-view />
      </div>
    </main>

    <!-- Mobile Bottom Tab Bar -->
    <nav class="md:hidden fixed bottom-0 inset-x-0 z-30 bg-white/95 backdrop-blur border-t border-stone-200 grid grid-cols-4 h-15 pb-safe">
      <button
        type="button"
        class="flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium"
        :class="route.path === '/deals' ? 'text-amber-600' : 'text-stone-500'"
        @click="go('/deals')"
      >
        <ShoppingBag class="w-5 h-5" />
        <span>逛好物</span>
      </button>
      <button
        type="button"
        class="flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium"
        :class="route.path === '/admin/tasks' ? 'text-stone-900' : 'text-stone-500'"
        @click="go('/admin/tasks')"
      >
        <ListChecks class="w-5 h-5" />
        <span>任务</span>
      </button>
      <button
        type="button"
        class="flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium"
        :class="route.path === '/admin/runs' ? 'text-stone-900' : 'text-stone-500'"
        @click="go('/admin/runs')"
      >
        <PlayCircle class="w-5 h-5" />
        <span>扫描</span>
      </button>
      <button
        type="button"
        class="flex flex-col items-center justify-center gap-0.5 text-[11px] font-medium"
        :class="['/admin/accounts', '/admin/risk', '/admin/settings'].includes(route.path) ? 'text-stone-900' : 'text-stone-500'"
        @click="mobileAdminDrawer = true"
      >
        <Menu class="w-5 h-5" />
        <span>更多管理</span>
      </button>
    </nav>

    <!-- Mobile More Admin Sheet -->
    <div
      v-if="mobileAdminDrawer"
      class="md:hidden fixed inset-0 z-40 bg-black/40 flex items-end"
      @click.self="mobileAdminDrawer = false"
    >
      <div class="w-full bg-white rounded-t-2xl p-4 space-y-2 shadow-2xl">
        <div class="flex items-center justify-between pb-2 border-b border-stone-100">
          <span class="text-sm font-semibold text-stone-900">管理端功能</span>
          <button type="button" class="p-1 text-stone-400" @click="mobileAdminDrawer = false">
            <X class="w-5 h-5" />
          </button>
        </div>
        <button
          v-for="item in adminNav"
          :key="item.to"
          type="button"
          class="w-full flex items-center gap-3 px-3 py-3 rounded-xl text-sm font-medium text-left"
          :class="route.path === item.to ? 'bg-stone-900 text-white' : 'text-stone-700 hover:bg-stone-100'"
          @click="go(item.to)"
        >
          <component :is="item.icon" class="w-4 h-4" />
          <span>{{ item.label }}</span>
        </button>
      </div>
    </div>
  </div>
</template>
