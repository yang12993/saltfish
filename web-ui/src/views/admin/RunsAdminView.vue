<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { Play, Copy, Check, Terminal } from 'lucide-vue-next';
import {
  api,
  type DecisionRecord,
  type LogEntry,
  type RunHistoryRow,
  type WatchTaskConfig,
} from '../../api/client';
import { copyText } from '../../utils/clipboard';
import { formatRelativeTime } from '../../utils/format';

const tasks = ref<WatchTaskConfig[]>([]);
const selectedTask = ref('');
const guestMode = ref(false);
const running = ref(false);
const logs = ref<LogEntry[]>([]);
const history = ref<RunHistoryRow[]>([]);
const decisions = ref<DecisionRecord[]>([]);
const subTab = ref<'runs' | 'decisions'>('runs');
const copiedPrompt = ref(false);
const errorMsg = ref('');

let eventSource: EventSource | null = null;

async function loadInitial() {
  try {
    const [tRes, stRes, hRes, dRes] = await Promise.all([
      api.getTasks(),
      api.getRunStatus(),
      api.getRunHistory(),
      api.getDecisions(),
    ]);
    tasks.value = tRes.tasks;
    running.value = stRes.running;
    logs.value = stRes.logs || [];
    history.value = hRes.runs;
    decisions.value = dRes.decisions;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '加载运行状态失败';
  }
}

function connectStream() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource('/api/runs/stream', { withCredentials: true });
  eventSource.addEventListener('log', (ev) => {
    try {
      const entry = JSON.parse((ev as MessageEvent).data) as LogEntry;
      if (!logs.value.some((l) => l.seq === entry.seq)) {
        logs.value.push(entry);
      }
    } catch {
      // ignore malformed log event
    }
  });
  eventSource.addEventListener('done', async () => {
    running.value = false;
    const [hRes, dRes] = await Promise.all([api.getRunHistory(), api.getDecisions()]);
    history.value = hRes.runs;
    decisions.value = dRes.decisions;
  });
}

async function startScan() {
  errorMsg.value = '';
  try {
    const res = await api.triggerScan({
      task_id: selectedTask.value || null,
      guest: guestMode.value,
      dry_run: false,
    });
    running.value = res.running;
    logs.value = res.logs || [];
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '触发扫描失败';
  }
}

async function copyReviewPrompt() {
  const ok = await copyText('请运行并审阅最新一轮 saltfish 扫描出的候选商品，写 pending.json 并执行 saltfish apply');
  if (ok) {
    copiedPrompt.value = true;
    setTimeout(() => {
      copiedPrompt.value = false;
    }, 1800);
  }
}

onMounted(async () => {
  await loadInitial();
  connectStream();
});

onBeforeUnmount(() => {
  if (eventSource) {
    eventSource.close();
    eventSource = null;
  }
});
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold text-stone-900">手动扫描与日志中心</h1>
        <p class="text-xs text-stone-500">Web 一键驱动本地 Chrome 采集候选；图文 AI 审阅由 Antigravity 定时或对话完成</p>
      </div>
      <button
        type="button"
        class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-stone-300 text-xs font-medium text-stone-700 hover:bg-stone-100 cursor-pointer"
        @click="copyReviewPrompt"
      >
        <component :is="copiedPrompt ? Check : Copy" class="w-3.5 h-3.5 text-emerald-600" />
        <span>{{ copiedPrompt ? '已复制审阅指令' : '复制让 Antigravity 审阅指令' }}</span>
      </button>
    </div>

    <div v-if="errorMsg" class="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2 text-xs text-rose-700">
      {{ errorMsg }}
    </div>

    <!-- Scan Trigger Card -->
    <div class="bg-white rounded-2xl border border-stone-200 p-4 flex flex-wrap items-center gap-3">
      <select v-model="selectedTask" class="rounded-xl border border-stone-300 px-3 py-2 text-xs bg-white min-w-48">
        <option value="">全量启用中的监控任务</option>
        <option v-for="t in tasks" :key="t.id" :value="t.id">{{ t.name }} ({{ t.id }})</option>
      </select>
      <label class="inline-flex items-center gap-1.5 text-xs text-stone-700">
        <input v-model="guestMode" type="checkbox" class="rounded" />
        <span>强制匿名访客 (--guest)</span>
      </label>
      <button
        type="button"
        :disabled="running"
        class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-amber-500 text-white text-xs font-semibold hover:bg-amber-600 disabled:opacity-50 cursor-pointer ml-auto"
        @click="startScan"
      >
        <Play class="w-4 h-4" />
        <span>{{ running ? 'Chrome 扫描执行中...' : '立即开始扫描' }}</span>
      </button>
    </div>

    <!-- SSE Live Console -->
    <div class="rounded-2xl bg-stone-900 text-stone-100 p-4 space-y-2">
      <div class="flex items-center justify-between text-xs text-stone-400">
        <div class="flex items-center gap-2">
          <Terminal class="w-4 h-4 text-emerald-400" />
          <span>实时执行日志流 (SSE)</span>
        </div>
        <span :class="running ? 'text-emerald-400' : 'text-stone-500'">
          {{ running ? '● 运行中' : '○ 空闲' }}
        </span>
      </div>
      <div class="h-56 overflow-y-auto font-mono text-xs space-y-1 bg-black/30 rounded-xl p-3">
        <div v-if="!logs.length" class="text-stone-500">点击上方「立即开始扫描」即可在此实时查看 Chrome 抓取与过滤过程...</div>
        <div v-for="line in logs" :key="line.seq" class="leading-relaxed break-all">
          <span class="text-stone-500">[{{ line.time.slice(11, 19) }}]</span>
          <span class="ml-2 text-stone-200">{{ line.message }}</span>
        </div>
      </div>
    </div>

    <!-- Bottom History Tabs -->
    <div class="flex gap-2">
      <button
        type="button"
        class="px-3.5 py-1.5 rounded-xl text-xs font-medium cursor-pointer"
        :class="subTab === 'runs' ? 'bg-stone-900 text-white' : 'bg-white border border-stone-200 text-stone-600'"
        @click="subTab = 'runs'"
      >
        历史扫描批次 ({{ history.length }})
      </button>
      <button
        type="button"
        class="px-3.5 py-1.5 rounded-xl text-xs font-medium cursor-pointer"
        :class="subTab === 'decisions' ? 'bg-stone-900 text-white' : 'bg-white border border-stone-200 text-stone-600'"
        @click="subTab = 'decisions'"
      >
        Antigravity 决策执行记录 ({{ decisions.length }})
      </button>
    </div>

    <div v-if="subTab === 'runs'" class="bg-white rounded-2xl border border-stone-200 overflow-hidden">
      <div v-if="!history.length" class="p-8 text-center text-xs text-stone-400">暂无扫描历史</div>
      <div v-else class="divide-y divide-stone-100">
        <div v-for="r in history" :key="r.run_id" class="p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div>
            <span class="font-mono font-semibold text-stone-900">{{ r.run_id }}</span>
            <span
              class="ml-2 px-2 py-0.5 rounded-full text-[11px]"
              :class="r.status === 'ok' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'"
            >
              {{ r.status }}
            </span>
            <div class="text-[11px] text-stone-400 mt-0.5">开始：{{ formatRelativeTime(r.started_at) }}</div>
          </div>
          <div class="text-stone-600 flex flex-wrap gap-3">
            <span>列表抓取：{{ r.summary?.items_seen_total ?? 0 }}</span>
            <span>硬过滤淘汰：{{ r.summary?.items_filtered_out ?? 0 }}</span>
            <span class="font-semibold text-amber-700">新增待审：{{ r.summary?.new_candidates ?? 0 }}</span>
          </div>
        </div>
      </div>
    </div>

    <div v-else class="space-y-3">
      <div v-if="!decisions.length" class="bg-white rounded-2xl border border-stone-200 p-8 text-center text-xs text-stone-400">
        暂无 data/decisions/applied_*.json 记录
      </div>
      <div v-for="d in decisions" :key="d.filename" class="bg-white rounded-2xl border border-stone-200 p-4 space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
          <div class="flex items-center gap-2">
            <code class="font-semibold text-stone-900">{{ d.filename }}</code>
            <span v-if="d.is_pending" class="px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 text-[11px]">待 apply</span>
          </div>
          <div class="text-stone-500">
            审阅 {{ d.marks_count }} 条 · 拉黑 {{ d.blacklist_count }} 个 · 推送 {{ d.notifications_count }} 条
          </div>
        </div>
        <div v-if="d.notifications.length" class="space-y-1 pt-1">
          <div v-for="n in d.notifications" :key="n.item_id" class="text-xs text-emerald-800 bg-emerald-50/70 rounded-lg px-2.5 py-1.5">
            推送：{{ n.title }}（{{ n.score ?? '-' }} 分{{ n.has_scripts ? ' · 含话术' : '' }}）
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
