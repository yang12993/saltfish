<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue';
import { Search, RefreshCw, ImageOff, MessageSquareText, Sparkles, CheckCheck } from 'lucide-vue-next';
import { api, type DealItem, type TaskMeta } from '../api/client';
import DealDrawer from '../components/DealDrawer.vue';
import {
  FOLLOWUP_BADGE_CLASSES,
  FOLLOWUP_LABELS,
  formatPrice,
  formatRelativeTime,
} from '../utils/format';

const loading = ref(true);
const items = ref<DealItem[]>([]);
const counts = ref<Record<string, number>>({});
const tasks = ref<TaskMeta[]>([]);
const errorMsg = ref('');

const selectedTask = ref('');
const selectedFollowup = ref('active');
const statusScope = ref<'recommended' | 'pending_review'>('recommended');
const searchQuery = ref('');
const sortBy = ref<'latest' | 'score'>('latest');

const pruningSold = ref(false);
const pruneMsg = ref('');
let prunePollTimer: number | null = null;

const activeDeal = ref<{ itemId: string; taskId: string } | null>(null);

async function loadDeals() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await api.getDeals({
      status: statusScope.value,
      task_id: selectedTask.value || undefined,
      followup_status: statusScope.value === 'recommended' ? selectedFollowup.value || undefined : undefined,
      q: searchQuery.value.trim() || undefined,
      sort: sortBy.value,
      limit: 60,
    });
    items.value = res.items;
    counts.value = res.counts || {};
    tasks.value = res.tasks || [];
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '加载好物列表失败';
  } finally {
    loading.value = false;
  }
}

watch([selectedTask, selectedFollowup, statusScope, sortBy], () => {
  loadDeals();
});

function stopPrunePoll() {
  if (prunePollTimer !== null) {
    window.clearInterval(prunePollTimer);
    prunePollTimer = null;
  }
}

async function handlePruneSold() {
  if (pruningSold.value) return;
  pruningSold.value = true;
  errorMsg.value = '';
  pruneMsg.value = '正在启动 Chrome 分批检查活跃好物是否在售，请稍候...';
  try {
    await api.triggerPruneSold({ force: true });
    stopPrunePoll();
    prunePollTimer = window.setInterval(async () => {
      try {
        const st = await api.getRunStatus();
        if (!st.running) {
          stopPrunePoll();
          pruningSold.value = false;
          if (st.last_error) {
            errorMsg.value = `检查已售失败：${st.last_error}`;
            pruneMsg.value = '';
          } else {
            const sum = (st.last_summary || {}) as Record<string, unknown>;
            const checked = Number(sum.checked ?? 0);
            const expired = Number(sum.marked_expired ?? 0);
            const freedMb = Number(sum.freed_mb ?? 0);
            const gateReason = String(sum.gate_reason || '');
            pruneMsg.value = gateReason
              ? `已售巡检部分完成（触发校验 ${gateReason}）：已检 ${checked} 件，下架/已售归档 ${expired} 件。`
              : `已售巡检完成：已检 ${checked} 件，自动归档已售/下架 ${expired} 件，释放失效图片缓存 ${freedMb} MB。`;
            await loadDeals();
          }
        }
      } catch {
        stopPrunePoll();
        pruningSold.value = false;
      }
    }, 1500);
  } catch (err) {
    pruningSold.value = false;
    pruneMsg.value = '';
    errorMsg.value = err instanceof Error ? err.message : '启动已售检查失败';
  }
}

onMounted(loadDeals);
onUnmounted(stopPrunePoll);
</script>

<template>
  <div class="space-y-4">
    <!-- Top Title & Controls -->
    <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold text-stone-900">逛好物工作台</h1>
        <p class="text-xs text-stone-500">
          实拍大图验机 · 按需复制话术 · 跟进流转 · 扫码/唤起闲鱼 App
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button
          type="button"
          class="px-3 py-1.5 rounded-xl text-xs font-medium border transition cursor-pointer"
          :class="
            statusScope === 'recommended'
              ? 'bg-stone-900 text-white border-stone-900'
              : 'bg-white text-stone-600 border-stone-200 hover:bg-stone-100'
          "
          @click="statusScope = 'recommended'"
        >
          已推荐 ({{ counts.recommended_total || 0 }})
        </button>
        <button
          type="button"
          class="px-3 py-1.5 rounded-xl text-xs font-medium border transition cursor-pointer"
          :class="
            statusScope === 'pending_review'
              ? 'bg-stone-900 text-white border-stone-900'
              : 'bg-white text-stone-600 border-stone-200 hover:bg-stone-100'
          "
          @click="statusScope = 'pending_review'"
        >
          待 AI 审阅 ({{ counts.pending_review || 0 }})
        </button>
        <button
          type="button"
          :disabled="pruningSold"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white border border-stone-200 text-xs font-medium text-stone-700 hover:bg-stone-100 disabled:opacity-50 cursor-pointer"
          title="分批检查最久未检的活跃好物，已售出/下架将自动归档并释放图片缓存"
          @click="handlePruneSold"
        >
          <CheckCheck class="w-3.5 h-3.5 text-emerald-600" />
          <span>{{ pruningSold ? '巡检在售中...' : '清理已售商品' }}</span>
        </button>
        <button
          type="button"
          class="p-2 rounded-xl bg-white border border-stone-200 text-stone-600 hover:bg-stone-100 cursor-pointer"
          title="刷新"
          @click="loadDeals"
        >
          <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': loading }" />
        </button>
      </div>
    </div>

    <!-- Filters Bar -->
    <div class="bg-white rounded-2xl border border-stone-200/90 p-3.5 space-y-3">
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="px-3 py-1 rounded-full text-xs font-medium border transition cursor-pointer"
          :class="selectedTask === '' ? 'bg-amber-500 text-white border-amber-500' : 'bg-stone-50 text-stone-700 border-stone-200'"
          @click="selectedTask = ''"
        >
          全部监控
        </button>
        <button
          v-for="t in tasks"
          :key="t.id"
          type="button"
          class="px-3 py-1 rounded-full text-xs font-medium border transition cursor-pointer"
          :class="selectedTask === t.id ? 'bg-amber-500 text-white border-amber-500' : 'bg-stone-50 text-stone-700 border-stone-200'"
          @click="selectedTask = t.id"
        >
          {{ t.keyword }} ({{ t.id }})
        </button>
      </div>

      <div v-if="statusScope === 'recommended'" class="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          class="px-2.5 py-1 rounded-lg text-xs font-medium transition cursor-pointer"
          :class="selectedFollowup === 'active' ? 'bg-stone-900 text-white' : 'bg-stone-100 text-stone-600 hover:bg-stone-200'"
          @click="selectedFollowup = 'active'"
        >
          活跃好物 ({{ counts.active_total ?? counts.recommended_total ?? 0 }})
        </button>
        <button
          type="button"
          class="px-2.5 py-1 rounded-lg text-xs font-medium transition cursor-pointer"
          :class="selectedFollowup === '' ? 'bg-stone-900 text-white' : 'bg-stone-100 text-stone-600 hover:bg-stone-200'"
          @click="selectedFollowup = ''"
        >
          全部历史 ({{ counts.recommended_total || 0 }})
        </button>
        <button
          v-for="(label, key) in FOLLOWUP_LABELS"
          :key="key"
          type="button"
          class="px-2.5 py-1 rounded-lg text-xs font-medium transition cursor-pointer"
          :class="selectedFollowup === key ? 'bg-stone-900 text-white' : 'bg-stone-100 text-stone-600 hover:bg-stone-200'"
          @click="selectedFollowup = key"
        >
          {{ label }} ({{ counts[key] || 0 }})
        </button>
      </div>

      <div class="flex flex-col sm:flex-row gap-2">
        <div class="relative flex-1">
          <Search class="w-4 h-4 text-stone-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            v-model="searchQuery"
            type="text"
            placeholder="搜索标题、AI 理由、卖家昵称或备注（按回车搜索）"
            class="w-full rounded-xl border border-stone-200 pl-9 pr-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
            @keyup.enter="loadDeals"
          />
        </div>
        <div class="flex gap-2">
          <select
            v-model="sortBy"
            class="rounded-xl border border-stone-200 bg-white px-3 py-2 text-xs font-medium text-stone-700"
          >
            <option value="latest">最新推送优先</option>
            <option value="score">AI 评分最高</option>
          </select>
          <button
            type="button"
            class="px-4 py-2 rounded-xl bg-stone-900 text-white text-xs font-medium hover:bg-stone-800 cursor-pointer"
            @click="loadDeals"
          >
            搜索
          </button>
        </div>
      </div>
    </div>

    <p v-if="pruneMsg" class="rounded-xl bg-emerald-50 border border-emerald-200 px-3.5 py-2.5 text-xs text-emerald-800">
      {{ pruneMsg }}
    </p>
    <p v-if="errorMsg" class="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2.5 text-xs text-rose-700">
      {{ errorMsg }}
    </p>

    <!-- Cards Grid -->
    <div v-if="loading" class="py-16 text-center text-sm text-stone-500">正在加载好物列表...</div>

    <div v-else-if="!items.length" class="rounded-2xl bg-white border border-stone-200 p-12 text-center space-y-2">
      <Sparkles class="w-8 h-8 text-amber-400 mx-auto" />
      <div class="text-sm font-medium text-stone-700">当前筛选条件下暂无商品</div>
      <div class="text-xs text-stone-400">可切换筛选状态，或在管理端触发一次扫描。</div>
    </div>

    <div v-else class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
      <article
        v-for="deal in items"
        :key="`${deal.task_id}-${deal.item_id}`"
        class="bg-white rounded-2xl border border-stone-200/90 overflow-hidden shadow-xs hover:shadow-md hover:border-amber-300 transition flex flex-col cursor-pointer"
        @click="activeDeal = { itemId: deal.item_id, taskId: deal.task_id }"
      >
        <div class="relative aspect-[16/10] bg-stone-100 overflow-hidden">
          <img
            v-if="deal.image_urls?.[0] || deal.cover_url"
            :src="deal.image_urls?.[0] || deal.cover_url"
            class="w-full h-full object-cover"
            alt=""
            loading="lazy"
          />
          <div v-else class="w-full h-full flex items-center justify-center text-stone-300">
            <ImageOff class="w-8 h-8" />
          </div>

          <div class="absolute top-2.5 left-2.5 flex items-center gap-1.5">
            <span
              v-if="deal.agent_score !== null"
              class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-stone-900/80 text-white backdrop-blur"
            >
              {{ deal.agent_score }} 分
            </span>
            <span
              v-if="deal.inquiry_script || deal.bargain_script"
              class="px-2 py-0.5 rounded-full text-[11px] font-medium bg-emerald-600/90 text-white flex items-center gap-1"
            >
              <MessageSquareText class="w-3 h-3" />
              <span>含话术</span>
            </span>
          </div>

          <span
            v-if="deal.image_urls?.length"
            class="absolute bottom-2 right-2 px-2 py-0.5 rounded-md text-[10px] font-medium bg-black/60 text-white"
          >
            {{ deal.image_urls.length }} 张实拍
          </span>
        </div>

        <div class="p-3.5 flex-1 flex flex-col justify-between gap-2.5">
          <div class="space-y-1.5">
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-baseline gap-2">
                <span class="text-lg font-extrabold text-rose-600">{{ formatPrice(deal.price, deal.price_raw) }}</span>
                <span
                  v-if="deal.market_summary?.diff_vs_median_pct !== null && deal.market_summary?.diff_vs_median_pct !== undefined"
                  class="text-[11px] font-medium px-1.5 py-0.5 rounded"
                  :class="
                    deal.market_summary.diff_vs_median_pct <= 0
                      ? 'bg-emerald-50 text-emerald-700'
                      : 'bg-amber-50 text-amber-700'
                  "
                >
                  {{ deal.market_summary.diff_vs_median_pct > 0 ? '+' : '' }}{{ deal.market_summary.diff_vs_median_pct }}% 中位价
                </span>
              </div>
              <span
                class="text-[11px] px-2 py-0.5 rounded-full border font-medium shrink-0"
                :class="FOLLOWUP_BADGE_CLASSES[deal.followup_status] || FOLLOWUP_BADGE_CLASSES.to_contact"
              >
                {{ FOLLOWUP_LABELS[deal.followup_status] || '待联系' }}
              </span>
            </div>

            <h3 class="text-sm font-semibold text-stone-900 line-clamp-2 leading-snug">{{ deal.title }}</h3>
            <p class="text-xs text-stone-600 line-clamp-2 leading-relaxed">
              {{ deal.agent_reason || deal.filter_reason || '点击查看详细图文与卖家画像' }}
            </p>
          </div>

          <div class="pt-2 border-t border-stone-100 flex items-center justify-between text-[11px] text-stone-400">
            <span class="truncate">
              {{ deal.seller_nick || '闲鱼卖家' }}
              <template v-if="deal.seller_summary?.head?.seller_credit"> · {{ deal.seller_summary.head.seller_credit }}</template>
            </span>
            <span class="shrink-0">{{ formatRelativeTime(deal.notified_at || deal.last_seen_at) }}</span>
          </div>
        </div>
      </article>
    </div>

    <DealDrawer
      :item-id="activeDeal?.itemId || null"
      :task-id="activeDeal?.taskId"
      @close="activeDeal = null"
      @updated="loadDeals"
    />
  </div>
</template>
