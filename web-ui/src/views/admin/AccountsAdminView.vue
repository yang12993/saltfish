<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { Upload, Trash2, ShieldCheck, Chrome, KeyRound } from 'lucide-vue-next';
import { api, type AccountInfo } from '../../api/client';
import { formatRelativeTime } from '../../utils/format';

const loading = ref(true);
const strategy = ref('auto');
const cooldownSec = ref(300);
const hasProfile = ref(false);
const accounts = ref<AccountInfo[]>([]);

const importTab = ref<'json' | 'header'>('json');
const accountName = ref('default');
const rawJson = ref('');
const headerText = ref('');
const importing = ref(false);
const checking = ref(false);
const checkResult = ref<{ logged_in: boolean; gate: string; session_mode: string; account: string | null } | null>(null);
const noticeMsg = ref('');
const errorMsg = ref('');

async function loadAccounts() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await api.getAccounts();
    strategy.value = res.strategy;
    cooldownSec.value = res.cooldown_sec;
    hasProfile.value = res.has_chrome_profile;
    accounts.value = res.accounts;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '加载账号池失败';
  } finally {
    loading.value = false;
  }
}

function handleFileSelect(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  if (!accountName.value || accountName.value === 'default') {
    accountName.value = file.name.replace(/\.json$/i, '') || 'default';
  }
  const reader = new FileReader();
  reader.onload = () => {
    rawJson.value = String(reader.result || '');
  };
  reader.readAsText(file, 'utf-8');
}

async function submitImport() {
  importing.value = true;
  errorMsg.value = '';
  noticeMsg.value = '';
  try {
    if (importTab.value === 'json') {
      const res = await api.importAccountJson(accountName.value, rawJson.value);
      noticeMsg.value = `已导入小号「${res.name}」（共 ${res.cookie_count} 条 Cookie，登录态=${res.has_login_cookies ? '有效' : '未知'}），已重置熔断状态。`;
      rawJson.value = '';
    } else {
      const res = await api.importAccountHeader(accountName.value, headerText.value);
      noticeMsg.value = `已导入小号「${res.name}」（共 ${res.cookie_count} 条 Cookie），已重置熔断状态。`;
      headerText.value = '';
    }
    await loadAccounts();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '导入失败';
  } finally {
    importing.value = false;
  }
}

async function removeAccount(name: string) {
  if (!window.confirm(`确定删除小号「${name}」的 Cookie 文件吗？`)) return;
  try {
    await api.deleteAccount(name);
    await loadAccounts();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '删除失败';
  }
}

async function runCheckLogin() {
  checking.value = true;
  errorMsg.value = '';
  checkResult.value = null;
  try {
    checkResult.value = await api.checkLogin();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '检测失败';
  } finally {
    checking.value = false;
  }
}

async function openChromeLogin() {
  errorMsg.value = '';
  noticeMsg.value = '';
  try {
    const res = await api.openLoginChrome();
    noticeMsg.value = res.message;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '启动扫码登录失败';
  }
}

onMounted(loadAccounts);
</script>

<template>
  <div class="space-y-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold text-stone-900">小号与账号池管理</h1>
        <p class="text-xs text-stone-500">兼容 ai-goofish-monitor 浏览器扩展导出的 JSON；后端绝不回显明文 Cookie</p>
      </div>
      <div class="flex flex-wrap gap-2">
        <button
          type="button"
          :disabled="checking"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-stone-300 text-xs font-medium text-stone-800 hover:bg-stone-100 disabled:opacity-50 cursor-pointer"
          @click="runCheckLogin"
        >
          <ShieldCheck class="w-4 h-4 text-emerald-600" />
          <span>{{ checking ? '正在用 Chrome 检测...' : '一键检测当前登录态' }}</span>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-stone-900 text-white text-xs font-medium hover:bg-stone-800 cursor-pointer"
          @click="openChromeLogin"
        >
          <Chrome class="w-4 h-4" />
          <span>打开本机 Chrome 扫码</span>
        </button>
      </div>
    </div>

    <div v-if="noticeMsg" class="rounded-xl bg-emerald-50 border border-emerald-200 px-3.5 py-2.5 text-xs text-emerald-800">
      {{ noticeMsg }}
    </div>
    <div v-if="errorMsg" class="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2.5 text-xs text-rose-700">
      {{ errorMsg }}
    </div>

    <div
      v-if="checkResult"
      class="rounded-2xl border p-4 text-xs flex flex-wrap items-center justify-between gap-2"
      :class="checkResult.logged_in ? 'bg-emerald-50 border-emerald-200 text-emerald-900' : 'bg-amber-50 border-amber-200 text-amber-900'"
    >
      <div>
        <strong>检测结果：{{ checkResult.logged_in ? '已登录有效' : '未登录或已失效' }}</strong>
        <span class="ml-3">模式：{{ checkResult.session_mode }}</span>
        <span v-if="checkResult.account" class="ml-3">使用账号：{{ checkResult.account }}</span>
      </div>
      <span>gate: {{ checkResult.gate || 'ok' }}</span>
    </div>

    <!-- Account List -->
    <div class="bg-white rounded-2xl border border-stone-200 p-4 space-y-3">
      <div class="flex items-center justify-between text-xs text-stone-500">
        <span>当前路由策略：<strong class="text-stone-800">{{ strategy }}</strong>（冷却 {{ cooldownSec }}s · 独立 Chrome Profile：{{ hasProfile ? '有' : '无' }}）</span>
        <span>{{ accounts.length }} 个小号文件</span>
      </div>

      <div v-if="loading" class="py-6 text-center text-xs text-stone-400">加载中...</div>
      <div v-else-if="!accounts.length" class="py-6 text-center text-xs text-stone-400">
        暂无小号 JSON，可在下方导入小号状态或 Cookie 请求头。
      </div>
      <div v-else class="divide-y divide-stone-100">
        <div
          v-for="acc in accounts"
          :key="acc.name"
          class="py-3 flex items-center justify-between gap-3"
        >
          <div class="flex items-center gap-3 min-w-0">
            <KeyRound class="w-4 h-4 text-amber-600 shrink-0" />
            <div class="min-w-0">
              <div class="flex items-center gap-2">
                <span class="font-semibold text-sm text-stone-900">{{ acc.name }}.json</span>
                <span
                  class="text-[11px] px-2 py-0.5 rounded-full"
                  :class="acc.has_login_cookies ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'"
                >
                  {{ acc.has_login_cookies ? '含关键登录 Cookie' : '缺少关键登录 Cookie' }}
                </span>
              </div>
              <div class="text-[11px] text-stone-400">
                {{ acc.cookie_count }} 条 Cookie · 更新于 {{ formatRelativeTime(acc.updated_at) }}
                <span v-if="acc.error" class="text-rose-600 ml-2">{{ acc.error }}</span>
              </div>
            </div>
          </div>
          <button
            type="button"
            class="p-2 rounded-xl text-rose-600 hover:bg-rose-50 cursor-pointer"
            title="删除账号"
            @click="removeAccount(acc.name)"
          >
            <Trash2 class="w-4 h-4" />
          </button>
        </div>
      </div>
    </div>

    <!-- Import Panel -->
    <div class="bg-white rounded-2xl border border-stone-200 p-4 sm:p-5 space-y-4">
      <div class="flex items-center gap-2 border-b border-stone-100 pb-3">
        <button
          type="button"
          class="px-3 py-1.5 rounded-xl text-xs font-medium cursor-pointer"
          :class="importTab === 'json' ? 'bg-stone-900 text-white' : 'bg-stone-100 text-stone-600'"
          @click="importTab = 'json'"
        >
          导入状态 JSON (xianyu_state.json)
        </button>
        <button
          type="button"
          class="px-3 py-1.5 rounded-xl text-xs font-medium cursor-pointer"
          :class="importTab === 'header' ? 'bg-stone-900 text-white' : 'bg-stone-100 text-stone-600'"
          @click="importTab = 'header'"
        >
          粘贴浏览器 Cookie 请求头
        </button>
      </div>

      <div class="max-w-xs">
        <label class="block text-xs font-medium text-stone-700 mb-1">保存账号名（将覆盖同名文件）</label>
        <input v-model="accountName" type="text" class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm" />
      </div>

      <div v-if="importTab === 'json'" class="space-y-3">
        <label class="inline-flex items-center gap-2 px-3.5 py-2 rounded-xl border border-dashed border-stone-300 bg-stone-50 text-xs text-stone-700 hover:bg-stone-100 cursor-pointer">
          <Upload class="w-4 h-4" />
          <span>选择本地 .json 文件（仅读取到当前表单，安全写入 data/accounts）</span>
          <input type="file" accept=".json,application/json" class="hidden" @change="handleFileSelect" />
        </label>
        <textarea
          v-model="rawJson"
          rows="5"
          placeholder='粘贴导出的 JSON 内容，例如 {"cookies": [...]}'
          class="w-full rounded-xl border border-stone-300 px-3 py-2 text-xs font-mono"
        />
      </div>

      <div v-else class="space-y-2">
        <label class="block text-xs text-stone-500">从浏览器 DevTools 请求头复制完整的 Cookie 字符串：</label>
        <textarea
          v-model="headerText"
          rows="4"
          placeholder="cookie2=...; unb=...; _tb_token_=..."
          class="w-full rounded-xl border border-stone-300 px-3 py-2 text-xs font-mono"
        />
      </div>

      <button
        type="button"
        :disabled="importing"
        class="px-5 py-2 rounded-xl bg-amber-500 text-white text-sm font-semibold hover:bg-amber-600 disabled:opacity-50 cursor-pointer"
        @click="submitImport"
      >
        {{ importing ? '正在导入...' : '保存小号凭证并重置熔断' }}
      </button>
    </div>
  </div>
</template>
