<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { useRouter } from 'vue-router';
import { Lock, ShieldCheck, Fish } from 'lucide-vue-next';
import { api, ApiError } from '../api/client';

const router = useRouter();
const loading = ref(true);
const submitting = ref(false);
const initialized = ref(true);
const password = ref('');
const confirmPassword = ref('');
const errorMsg = ref('');

onMounted(async () => {
  try {
    const st = await api.authStatus();
    initialized.value = st.initialized;
    if (st.authenticated) {
      router.replace('/deals');
    }
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '无法连接本地服务';
  } finally {
    loading.value = false;
  }
});

async function handleSubmit() {
  errorMsg.value = '';
  if (!password.value.trim() || password.value.trim().length < 4) {
    errorMsg.value = '密码至少需要 4 个字符';
    return;
  }
  if (!initialized.value && password.value !== confirmPassword.value) {
    errorMsg.value = '两次输入的密码不一致';
    return;
  }

  submitting.value = true;
  try {
    if (initialized.value) {
      await api.authLogin(password.value);
    } else {
      await api.authSetup(password.value.trim());
    }
    router.replace('/deals');
  } catch (err) {
    errorMsg.value = err instanceof ApiError ? err.message : '登录失败，请重试';
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="min-h-screen flex items-center justify-center bg-gradient-to-br from-stone-100 via-amber-50/40 to-emerald-50/40 px-4 py-10">
    <div class="w-full max-w-md rounded-2xl bg-white border border-stone-200/80 shadow-xl shadow-stone-200/50 p-6 sm:p-8">
      <div class="flex items-center gap-3 mb-6">
        <div class="w-11 h-11 rounded-xl bg-amber-500 text-white flex items-center justify-center shadow-sm">
          <Fish class="w-6 h-6" />
        </div>
        <div>
          <h1 class="text-xl font-bold text-stone-900">Saltfish 闲鱼工作台</h1>
          <p class="text-xs text-stone-500">本地零外部 API 捡漏终端 · 局域网安全访问</p>
        </div>
      </div>

      <div v-if="loading" class="py-10 text-center text-sm text-stone-500">正在检查本地会话状态...</div>

      <form v-else class="space-y-4" @submit.prevent="handleSubmit">
        <div
          v-if="!initialized"
          class="rounded-xl bg-emerald-50 border border-emerald-200 px-3.5 py-2.5 text-xs text-emerald-800 flex items-start gap-2"
        >
          <ShieldCheck class="w-4 h-4 mt-0.5 shrink-0" />
          <span>首次使用请设置本地访问密码（至少 4 位）。之后电脑和同局域网手机均使用此密码登录。</span>
        </div>

        <div>
          <label class="block text-sm font-medium text-stone-700 mb-1.5">
            {{ initialized ? '输入本地访问密码' : '设置本地访问密码' }}
          </label>
          <div class="relative">
            <Lock class="w-4 h-4 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2" />
            <input
              v-model="password"
              type="password"
              autocomplete="current-password"
              placeholder="至少 4 位密码"
              class="w-full rounded-xl border border-stone-300 bg-white pl-9 pr-3.5 py-2.5 text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-500/20"
            />
          </div>
        </div>

        <div v-if="!initialized">
          <label class="block text-sm font-medium text-stone-700 mb-1.5">确认密码</label>
          <input
            v-model="confirmPassword"
            type="password"
            autocomplete="new-password"
            placeholder="再次输入密码"
            class="w-full rounded-xl border border-stone-300 bg-white px-3.5 py-2.5 text-sm focus:border-amber-500 focus:outline-none focus:ring-2 focus:ring-amber-500/20"
          />
        </div>

        <p v-if="errorMsg" class="text-xs text-rose-600 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
          {{ errorMsg }}
        </p>

        <button
          type="submit"
          :disabled="submitting"
          class="w-full rounded-xl bg-stone-900 text-white py-2.5 text-sm font-medium hover:bg-stone-800 disabled:opacity-50 transition cursor-pointer"
        >
          {{ submitting ? '请稍候...' : initialized ? '登录进入工作台（30天免重登）' : '完成设置并进入' }}
        </button>
      </form>
    </div>
  </div>
</template>
