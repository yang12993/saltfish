<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import {
  X,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  Copy,
  Check,
  ExternalLink,
  Smartphone,
  QrCode,
  ShieldBan,
  MessageSquareText,
  ZoomIn,
  RefreshCw,
  ImageDown,
  ScanText,
} from 'lucide-vue-next';
import { api, type DealItem } from '../api/client';
import { copyText } from '../utils/clipboard';
import { generateQrDataUrl } from '../utils/qrcode';
import { FOLLOWUP_LABELS, formatPrice, formatRelativeTime } from '../utils/format';

const props = defineProps<{
  itemId: string | null;
  taskId?: string;
}>();

const emit = defineEmits<{
  close: [];
  updated: [];
}>();

const loading = ref(false);
const deal = ref<DealItem | null>(null);
const activeImgIdx = ref(0);
const zoomOpen = ref(false);
const scriptsExpanded = ref(false);
const copiedKey = ref('');
const qrDataUrl = ref('');
const showMobileQr = ref(false);
const noteDraft = ref('');
const noteSaving = ref(false);
const noteSavedTip = ref(false);
const blacklistModal = ref(false);
const blacklistReason = ref('实拍图/主页疑似职业贩子或机况异常');
const dismissSellerItems = ref(true);
const checkingAvail = ref(false);
const availResult = ref<{ checked: boolean; available: boolean; item_status_str: string; reason: string } | null>(null);
const syncingImages = ref(false);
const runningOcr = ref(false);
const actionError = ref('');

const OCR_TYPE_LABELS: Record<string, string> = {
  aisi_report: '爱思报告',
  shalou_report: '沙漏报告',
  ios_about: '关于本机',
  ios_battery_parts: '电池/零件',
};

const images = computed(() => {
  if (!deal.value) return [];
  if (deal.value.image_urls?.length) return deal.value.image_urls;
  if (deal.value.cover_url) return [deal.value.cover_url];
  return [];
});

const totalImageCount = computed(() => {
  if (!deal.value) return 0;
  return Math.max(deal.value.total_image_count ?? 0, images.value.length);
});

const cachedImageCount = computed(() => {
  if (!deal.value) return 0;
  return deal.value.cached_image_count ?? deal.value.image_urls?.length ?? 0;
});

const hasUncachedImages = computed(() => totalImageCount.value > cachedImageCount.value);

function stepImage(delta: number) {
  const len = images.value.length;
  if (len <= 1) return;
  activeImgIdx.value = (activeImgIdx.value + delta + len) % len;
}

function handleLightboxKeydown(e: KeyboardEvent) {
  if (!zoomOpen.value) return;
  if (e.key === 'Escape') {
    zoomOpen.value = false;
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault();
    stepImage(-1);
  } else if (e.key === 'ArrowRight') {
    e.preventDefault();
    stepImage(1);
  }
}

watch(zoomOpen, (open) => {
  if (open) {
    window.addEventListener('keydown', handleLightboxKeydown);
  } else {
    window.removeEventListener('keydown', handleLightboxKeydown);
  }
});

onUnmounted(() => {
  window.removeEventListener('keydown', handleLightboxKeydown);
});

const hasScripts = computed(() => {
  if (!deal.value) return false;
  return Boolean(deal.value.inquiry_script?.trim() || deal.value.bargain_script?.trim());
});

watch(
  () => [props.itemId, props.taskId] as const,
  async ([id, tid]) => {
    if (!id) {
      deal.value = null;
      return;
    }
    loading.value = true;
    actionError.value = '';
    activeImgIdx.value = 0;
    scriptsExpanded.value = false;
    showMobileQr.value = false;
    qrDataUrl.value = '';
    availResult.value = null;
    try {
      const detail = await api.getDeal(id, tid);
      deal.value = detail;
      noteDraft.value = detail.user_note || '';
      if (detail.mobile_url) {
        qrDataUrl.value = await generateQrDataUrl(detail.mobile_url);
      }
    } catch (err) {
      actionError.value = err instanceof Error ? err.message : '加载详情失败';
    } finally {
      loading.value = false;
    }
  },
  { immediate: true },
);

async function doCopy(key: string, text: string) {
  const ok = await copyText(text);
  if (ok) {
    copiedKey.value = key;
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = '';
    }, 1800);
  } else {
    actionError.value = '浏览器拦截了复制，请长按文本手动复制。';
  }
}

async function setFollowup(statusKey: string) {
  if (!deal.value) return;
  try {
    await api.patchFollowup(
      deal.value.item_id,
      { followup_status: statusKey },
      deal.value.task_id,
    );
    deal.value.followup_status = statusKey;
    emit('updated');
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '更新状态失败';
  }
}

async function saveNote() {
  if (!deal.value || noteDraft.value === (deal.value.user_note || '')) return;
  noteSaving.value = true;
  try {
    await api.patchFollowup(
      deal.value.item_id,
      { user_note: noteDraft.value },
      deal.value.task_id,
    );
    deal.value.user_note = noteDraft.value;
    noteSavedTip.value = true;
    setTimeout(() => {
      noteSavedTip.value = false;
    }, 1500);
    emit('updated');
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '保存备忘失败';
  } finally {
    noteSaving.value = false;
  }
}

async function confirmBlacklist() {
  if (!deal.value) return;
  try {
    await api.blacklistDealSeller(
      deal.value.item_id,
      { reason: blacklistReason.value.trim() || '人工标记拉黑', dismiss_items: dismissSellerItems.value },
      deal.value.task_id,
    );
    deal.value.is_blacklisted = true;
    if (dismissSellerItems.value) {
      deal.value.followup_status = 'dismissed';
    }
    blacklistModal.value = false;
    emit('updated');
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '拉黑失败';
  }
}

async function checkAvailabilityNow() {
  if (!deal.value) return;
  checkingAvail.value = true;
  actionError.value = '';
  try {
    const res = await api.checkDealAvailability(deal.value.item_id, deal.value.task_id);
    availResult.value = res;
    if (res.followup_status !== deal.value.followup_status) {
      deal.value.followup_status = res.followup_status;
      emit('updated');
    }
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '在售检测失败';
  } finally {
    checkingAvail.value = false;
  }
}

async function syncAllImages() {
  if (!deal.value) return;
  syncingImages.value = true;
  actionError.value = '';
  try {
    const res = await api.syncDealImages(deal.value.item_id, deal.value.task_id);
    deal.value.image_urls = res.image_urls;
    deal.value.cached_image_count = res.cached_image_count;
    deal.value.total_image_count = res.total_image_count;
    if (activeImgIdx.value >= res.image_urls.length) {
      activeImgIdx.value = 0;
    }
    emit('updated');
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : '补拉实拍图失败';
  } finally {
    syncingImages.value = false;
  }
}

async function runOcrNow() {
  if (!deal.value) return;
  runningOcr.value = true;
  actionError.value = '';
  try {
    const res = await api.runDealOcr(deal.value.item_id, deal.value.task_id);
    deal.value.ocr_summary = res.ocr_summary;
    emit('updated');
  } catch (err) {
    actionError.value = err instanceof Error ? err.message : 'OCR 识别失败';
  } finally {
    runningOcr.value = false;
  }
}
</script>

<template>
  <div
    v-if="itemId"
    class="fixed inset-0 z-50 bg-black/50 backdrop-blur-[1px] flex justify-end"
    @click.self="emit('close')"
  >
    <div class="w-full max-w-2xl bg-white h-full overflow-y-auto shadow-2xl flex flex-col">
      <!-- Header -->
      <div class="sticky top-0 z-10 bg-white/95 backdrop-blur border-b border-stone-200 px-4 sm:px-6 py-3.5 flex items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="text-xs text-stone-400">商品 ID: {{ itemId }}</div>
          <h2 class="font-bold text-stone-900 truncate text-base">
            {{ deal?.title || '正在加载详情...' }}
          </h2>
        </div>
        <button
          type="button"
          class="p-2 rounded-xl hover:bg-stone-100 text-stone-500 shrink-0 cursor-pointer"
          @click="emit('close')"
        >
          <X class="w-5 h-5" />
        </button>
      </div>

      <div v-if="loading" class="p-10 text-center text-sm text-stone-500">正在加载实拍图与历史详情...</div>

      <div v-else-if="deal" class="p-4 sm:p-6 space-y-5 flex-1">
        <p v-if="actionError" class="rounded-xl bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-700">
          {{ actionError }}
        </p>

        <!-- Image Carousel -->
        <div v-if="images.length" class="space-y-2">
          <div class="relative rounded-2xl overflow-hidden bg-stone-100 aspect-[4/3] flex items-center justify-center group">
            <img
              :src="images[activeImgIdx]"
              class="max-h-full max-w-full object-contain cursor-zoom-in"
              alt="商品实拍图"
              @click="zoomOpen = true"
            />
            <button
              type="button"
              class="absolute bottom-2.5 right-2.5 bg-black/60 text-white rounded-lg px-2 py-1 text-xs flex items-center gap-1"
              @click="zoomOpen = true"
            >
              <ZoomIn class="w-3.5 h-3.5" />
              <span>{{ activeImgIdx + 1 }} / {{ images.length }} 放大</span>
            </button>
            <button
              v-if="images.length > 1"
              type="button"
              class="absolute left-2 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-white/85 shadow flex items-center justify-center text-stone-800 cursor-pointer"
              @click="activeImgIdx = (activeImgIdx - 1 + images.length) % images.length"
            >
              <ChevronLeft class="w-4 h-4" />
            </button>
            <button
              v-if="images.length > 1"
              type="button"
              class="absolute right-2 top-1/2 -translate-y-1/2 w-8 h-8 rounded-full bg-white/85 shadow flex items-center justify-center text-stone-800 cursor-pointer"
              @click="activeImgIdx = (activeImgIdx + 1) % images.length"
            >
              <ChevronRight class="w-4 h-4" />
            </button>
          </div>
          <div v-if="images.length > 1" class="flex gap-2 overflow-x-auto pb-1">
            <button
              v-for="(img, idx) in images"
              :key="img"
              type="button"
              class="w-16 h-16 rounded-lg overflow-hidden border-2 shrink-0 cursor-pointer"
              :class="idx === activeImgIdx ? 'border-amber-500' : 'border-transparent opacity-70 hover:opacity-100'"
              @click="activeImgIdx = idx"
            >
              <img :src="img" class="w-full h-full object-cover" alt="" />
            </button>
          </div>
          <div class="flex items-center justify-between gap-2 text-xs text-stone-500 pt-0.5">
            <span>实拍图：已缓存 {{ cachedImageCount }} / 共 {{ totalImageCount }} 张</span>
            <button
              v-if="hasUncachedImages"
              type="button"
              :disabled="syncingImages"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 hover:bg-amber-100 disabled:opacity-50 font-medium cursor-pointer"
              @click="syncAllImages"
            >
              <ImageDown class="w-3.5 h-3.5" />
              <span>{{ syncingImages ? '正在补拉原图...' : `补拉全部 ${totalImageCount} 张实拍图` }}</span>
            </button>
          </div>
        </div>

        <!-- Price & Market Summary -->
        <div class="rounded-2xl border border-stone-200 bg-stone-50/70 p-4 flex flex-wrap items-center justify-between gap-3">
          <div>
            <div class="flex items-baseline gap-2.5">
              <span class="text-2xl font-extrabold text-rose-600">{{ formatPrice(deal.price, deal.price_raw) }}</span>
              <span v-if="deal.agent_score !== null" class="px-2 py-0.5 rounded-full text-xs font-semibold bg-amber-100 text-amber-900">
                AI 评分 {{ deal.agent_score }}/10
              </span>
              <span v-if="deal.is_blacklisted" class="px-2 py-0.5 rounded-full text-xs font-semibold bg-rose-100 text-rose-800">
                已拉黑卖家
              </span>
            </div>
            <div class="text-xs text-stone-500 mt-1 flex flex-wrap gap-x-3 gap-y-1">
              <span>城市：{{ deal.city || '未知' }}</span>
              <span>采集：{{ formatRelativeTime(deal.notified_at || deal.last_seen_at) }}</span>
              <span v-for="tag in deal.seller_tags" :key="tag" class="text-emerald-700 font-medium">#{{ tag }}</span>
            </div>
          </div>

          <div v-if="deal.market_summary?.baseline_median" class="text-right">
            <div class="text-xs text-stone-500">30天行情中位数 {{ formatPrice(deal.market_summary.baseline_median) }}</div>
            <div
              class="text-xs font-semibold mt-0.5"
              :class="(deal.market_summary.diff_vs_median_pct || 0) <= 0 ? 'text-emerald-700' : 'text-amber-700'"
            >
              {{ deal.market_summary.position_label || '' }}
              <span v-if="deal.market_summary.diff_vs_median_pct !== null">
                ({{ (deal.market_summary.diff_vs_median_pct || 0) > 0 ? '+' : '' }}{{ deal.market_summary.diff_vs_median_pct }}%)
              </span>
            </div>
          </div>
        </div>

        <!-- AI Reason -->
        <div class="rounded-2xl border border-amber-200/80 bg-amber-50/50 p-4 space-y-1.5">
          <div class="text-xs font-semibold text-amber-900">AI 图文审阅结论</div>
          <p class="text-sm text-stone-800 leading-relaxed">{{ deal.agent_reason || deal.filter_reason || '暂无审阅说明' }}</p>
        </div>

        <!-- Local OCR Inspection Summary -->
        <div class="rounded-2xl border border-stone-200 bg-white p-4 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
              <ScanText class="w-4 h-4 text-sky-600" />
              <span class="text-xs font-semibold text-stone-800">本地 OCR 验机 / 系统截图解析</span>
              <span
                v-if="deal.ocr_summary?.hard_reject"
                class="text-[10px] px-2 py-0.5 rounded-full bg-rose-100 text-rose-800 font-semibold"
              >
                命中硬伤红线
              </span>
              <span
                v-else-if="deal.ocr_summary?.matched_reports?.length"
                class="text-[10px] px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 font-medium"
              >
                已命中 {{ deal.ocr_summary.matched_reports.length }} 张验机/系统图
              </span>
              <span
                v-if="deal.ocr_summary?.provider"
                class="text-[10px] px-2 py-0.5 rounded-full bg-stone-100 text-stone-600 font-mono"
              >
                {{ deal.ocr_summary.provider }}
              </span>
            </div>
            <button
              type="button"
              :disabled="runningOcr"
              class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-stone-300 text-xs text-stone-700 hover:bg-stone-100 disabled:opacity-50 cursor-pointer"
              @click="runOcrNow"
            >
              <RefreshCw class="w-3 h-3" :class="{ 'animate-spin': runningOcr }" />
              <span>{{ runningOcr ? 'OCR 识别中...' : (deal.ocr_summary?.scanned_count ? '重新 OCR 识别' : '立即 OCR 识别') }}</span>
            </button>
          </div>

          <template v-if="deal.ocr_summary?.matched_reports?.length">
            <div class="flex flex-wrap gap-1.5 text-[11px]">
              <span
                v-for="rep in deal.ocr_summary.matched_reports"
                :key="`${rep.image_index}-${rep.report_type}`"
                class="px-2 py-0.5 rounded-lg bg-sky-50 text-sky-800 border border-sky-200"
              >
                第 {{ rep.image_index }} 张 · {{ OCR_TYPE_LABELS[rep.report_type] || rep.report_type }}
              </span>
              <span v-if="deal.ocr_summary.model" class="px-2 py-0.5 rounded-lg bg-stone-100 text-stone-700">
                {{ deal.ocr_summary.model }}
              </span>
              <span v-if="deal.ocr_summary.capacity" class="px-2 py-0.5 rounded-lg bg-stone-100 text-stone-700">
                {{ deal.ocr_summary.capacity }}
              </span>
              <span v-if="deal.ocr_summary.region" class="px-2 py-0.5 rounded-lg bg-stone-100 text-stone-700">
                {{ deal.ocr_summary.region }}
              </span>
              <span v-if="deal.ocr_summary.lock_status" class="px-2 py-0.5 rounded-lg bg-stone-100 text-stone-700">
                {{ deal.ocr_summary.lock_status }}
              </span>
              <span
                v-if="deal.ocr_summary.battery_health_pct !== null && deal.ocr_summary.battery_health_pct !== undefined"
                class="px-2 py-0.5 rounded-lg bg-stone-100 text-stone-700"
              >
                电池 {{ deal.ocr_summary.battery_health_pct }}%
              </span>
            </div>

            <div
              v-if="deal.ocr_summary.hard_reject_reasons?.length"
              class="rounded-xl bg-rose-50 border border-rose-200 px-3 py-2 text-xs text-rose-800 space-y-0.5"
            >
              <div class="font-semibold">硬伤告警：</div>
              <div v-for="(r, i) in deal.ocr_summary.hard_reject_reasons" :key="i">• {{ r }}</div>
            </div>

            <div
              v-if="deal.ocr_summary.soft_warnings?.length"
              class="rounded-xl bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-800 space-y-0.5"
            >
              <div class="font-semibold">风险提示：</div>
              <div v-for="(w, i) in deal.ocr_summary.soft_warnings" :key="i">• {{ w }}</div>
            </div>
          </template>
          <p v-else-if="deal.ocr_summary?.scanned_count" class="text-xs text-stone-500">
            已扫描 {{ deal.ocr_summary.scanned_count }} 张本地缓存图，未检测到爱思/沙漏/关于本机/电池截图。
          </p>
          <p v-else class="text-xs text-stone-400">
            尚未运行本地 OCR 解析；若商品图包含爱思报告、关于本机或电池截图，可点击右上角立即解析。
          </p>
        </div>

        <!-- Collapsible Inquiry & Bargain Scripts (按需展开) -->
        <div class="rounded-2xl border border-stone-200 bg-white overflow-hidden">
          <button
            type="button"
            class="w-full px-4 py-3 flex items-center justify-between text-left hover:bg-stone-50 transition cursor-pointer"
            @click="scriptsExpanded = !scriptsExpanded"
          >
            <div class="flex items-center gap-2">
              <MessageSquareText class="w-4 h-4 text-amber-600" />
              <span class="text-sm font-semibold text-stone-900">询问与砍价话术</span>
              <span
                class="text-[11px] px-2 py-0.5 rounded-full"
                :class="hasScripts ? 'bg-emerald-50 text-emerald-700' : 'bg-stone-100 text-stone-500'"
              >
                {{ hasScripts ? '按需展开 · 一键复制' : '本条暂无预置话术' }}
              </span>
            </div>
            <component :is="scriptsExpanded ? ChevronUp : ChevronDown" class="w-4 h-4 text-stone-400" />
          </button>

          <div v-if="scriptsExpanded" class="border-t border-stone-100 p-4 space-y-3 bg-stone-50/50">
            <div v-if="deal.inquiry_script" class="rounded-xl bg-white border border-stone-200 p-3">
              <div class="flex items-center justify-between mb-1.5">
                <span class="text-xs font-semibold text-sky-800">询问话术</span>
                <button
                  type="button"
                  class="inline-flex items-center gap-1 text-xs px-2.5 py-1 rounded-lg bg-stone-900 text-white hover:bg-stone-800 cursor-pointer"
                  @click="doCopy('inq', deal.inquiry_script)"
                >
                  <component :is="copiedKey === 'inq' ? Check : Copy" class="w-3.5 h-3.5" />
                  <span>{{ copiedKey === 'inq' ? '已复制' : '复制' }}</span>
                </button>
              </div>
              <p class="text-sm text-stone-800 leading-relaxed select-all">{{ deal.inquiry_script }}</p>
            </div>

            <div v-if="deal.bargain_script" class="rounded-xl bg-white border border-stone-200 p-3">
              <div class="flex items-center justify-between mb-1.5">
                <span class="text-xs font-semibold text-violet-800">砍价话术</span>
                <button
                  type="button"
                  class="inline-flex items-center gap-1 text-xs px-2.5 py-1 rounded-lg bg-stone-900 text-white hover:bg-stone-800 cursor-pointer"
                  @click="doCopy('barg', deal.bargain_script)"
                >
                  <component :is="copiedKey === 'barg' ? Check : Copy" class="w-3.5 h-3.5" />
                  <span>{{ copiedKey === 'barg' ? '已复制' : '复制' }}</span>
                </button>
              </div>
              <p class="text-sm text-stone-800 leading-relaxed select-all">{{ deal.bargain_script }}</p>
            </div>

            <p v-if="!hasScripts" class="text-xs text-stone-500">
              本条商品信息明确，无需额外前置话术；你也可以直接去闲鱼确认发货时间后拍下。
            </p>
          </div>
        </div>

        <!-- Follow-up Workflow -->
        <div class="rounded-2xl border border-stone-200 p-4 space-y-3">
          <div class="flex items-center justify-between">
            <span class="text-xs font-semibold text-stone-700">个人跟进状态</span>
            <button
              v-if="!deal.is_blacklisted"
              type="button"
              class="inline-flex items-center gap-1 text-xs text-rose-600 hover:text-rose-700 font-medium cursor-pointer"
              @click="blacklistModal = true"
            >
              <ShieldBan class="w-3.5 h-3.5" />
              <span>拉黑该卖家</span>
            </button>
          </div>

          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="(label, key) in FOLLOWUP_LABELS"
              :key="key"
              type="button"
              class="px-3 py-1.5 rounded-xl text-xs font-medium border transition cursor-pointer"
              :class="
                deal.followup_status === key
                  ? 'bg-stone-900 text-white border-stone-900'
                  : 'bg-white text-stone-700 border-stone-200 hover:bg-stone-100'
              "
              @click="setFollowup(key)"
            >
              {{ label }}
            </button>
          </div>

          <div>
            <div class="flex items-center justify-between mb-1">
              <label class="text-xs text-stone-500">个人跟进备忘（失焦自动保存）</label>
              <span v-if="noteSaving" class="text-[11px] text-stone-400">保存中...</span>
              <span v-else-if="noteSavedTip" class="text-[11px] text-emerald-600">已保存</span>
            </div>
            <textarea
              v-model="noteDraft"
              rows="2"
              placeholder="例如：卖家回复非卡贴、电池健康 92%，约定 370 包邮..."
              class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm focus:border-amber-500 focus:outline-none"
              @blur="saveNote"
            />
          </div>
        </div>

        <!-- Cross-Device Open Goofish -->
        <div class="rounded-2xl border border-stone-200 bg-stone-50/70 p-4 space-y-3">
          <div class="text-xs font-semibold text-stone-700">直达闲鱼下单 / 沟通</div>
          <div class="flex flex-col sm:flex-row sm:items-center gap-4">
            <!-- Mobile Primary CTA + Desktop Link -->
            <div class="flex-1 space-y-2">
              <div class="flex flex-wrap gap-2">
                <a
                  :href="deal.mobile_url"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-amber-500 text-white text-sm font-semibold hover:bg-amber-600 transition"
                >
                  <Smartphone class="w-4 h-4" />
                  <span>手机浏览器打开闲鱼 App</span>
                </a>
                <a
                  :href="deal.desktop_url"
                  target="_blank"
                  rel="noopener noreferrer"
                  class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-stone-300 text-stone-800 text-sm font-medium hover:bg-stone-100 transition"
                >
                  <ExternalLink class="w-4 h-4" />
                  <span>打开网页版</span>
                </a>
                <button
                  type="button"
                  class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-stone-300 text-stone-700 text-sm font-medium hover:bg-stone-100 cursor-pointer"
                  @click="doCopy('url', deal.desktop_url)"
                >
                  <component :is="copiedKey === 'url' ? Check : Copy" class="w-4 h-4" />
                  <span>{{ copiedKey === 'url' ? '链接已复制' : '复制链接' }}</span>
                </button>
                <button
                  type="button"
                  :disabled="checkingAvail"
                  class="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-white border border-stone-300 text-stone-700 text-sm font-medium hover:bg-stone-100 disabled:opacity-50 cursor-pointer"
                  @click="checkAvailabilityNow"
                >
                  <RefreshCw class="w-4 h-4" :class="{ 'animate-spin': checkingAvail }" />
                  <span>{{ checkingAvail ? '检测中...' : '实时检测是否在售' }}</span>
                </button>
              </div>
              <div v-if="availResult" class="text-xs">
                <span
                  v-if="!availResult.checked"
                  class="inline-block px-2.5 py-1 rounded-lg bg-amber-50 text-amber-800 border border-amber-200"
                >
                  未能完成检测（{{ availResult.reason }}）
                </span>
                <span
                  v-else-if="availResult.available"
                  class="inline-block px-2.5 py-1 rounded-lg bg-emerald-50 text-emerald-800 border border-emerald-200 font-medium"
                >
                  在售（{{ availResult.item_status_str || '在线' }}）
                </span>
                <span
                  v-else
                  class="inline-block px-2.5 py-1 rounded-lg bg-rose-50 text-rose-800 border border-rose-200 font-medium"
                >
                  {{ availResult.item_status_str || '已卖掉/下架' }}（{{ availResult.reason }}），已自动标为「已失效」
                </span>
              </div>
              <p class="text-[11px] text-stone-500">
                提示：在手机浏览器（Safari/Chrome）点击橙色按钮可直接唤起闲鱼 App；电脑看图时直接用闲鱼 App 扫右侧二维码即可。
              </p>
              <button
                type="button"
                class="sm:hidden inline-flex items-center gap-1 text-xs text-stone-600 underline"
                @click="showMobileQr = !showMobileQr"
              >
                <QrCode class="w-3.5 h-3.5" />
                <span>{{ showMobileQr ? '收起二维码' : '显示二维码' }}</span>
              </button>
            </div>

            <!-- QR Code (always visible on desktop, toggleable on mobile) -->
            <div
              v-if="qrDataUrl"
              class="shrink-0 bg-white p-2 rounded-xl border border-stone-200 text-center"
              :class="showMobileQr ? 'block self-start' : 'hidden sm:block'"
            >
              <img :src="qrDataUrl" class="w-28 h-28 mx-auto" alt="闲鱼扫码直达" />
              <div class="text-[10px] text-stone-500 mt-1">闲鱼 App 扫码直达</div>
            </div>
          </div>
        </div>

        <!-- Original Description & Seller Profile -->
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <div class="rounded-2xl border border-stone-200 p-4 space-y-1.5">
            <div class="text-xs font-semibold text-stone-700">卖家原文描述</div>
            <p class="text-xs text-stone-600 whitespace-pre-wrap leading-relaxed">
              {{ deal.detail?.desc || '暂无原文详情' }}
            </p>
          </div>

          <div class="rounded-2xl border border-stone-200 p-4 space-y-2">
            <div class="flex items-center justify-between gap-2">
              <div class="text-xs font-semibold text-stone-700">卖家画像摘要</div>
              <span
                v-if="deal.seller_summary?.stats && (deal.seller_summary.stats.digital_sold_count >= 2 || deal.seller_summary.stats.digital_selling_count >= 3)"
                class="text-[10px] px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200 font-semibold"
              >
                高频出机提醒
              </span>
            </div>
            <div class="text-xs text-stone-600 space-y-1">
              <div>昵称：{{ deal.seller_summary?.head?.display_name || deal.seller_nick || '-' }}</div>
              <div>卖家信用：{{ deal.seller_summary?.head?.seller_credit || '-' }}</div>
              <div>买家信用：{{ deal.seller_summary?.head?.buyer_credit || '-' }}</div>
              <div v-if="deal.seller_summary?.reputation?.seller_positive_rate || deal.seller_summary?.reputation?.buyer_positive_rate">
                好评率：卖家 {{ deal.seller_summary.reputation.seller_positive_rate || '-' }}（{{ deal.seller_summary.reputation.seller_positive_count || '-' }}） /
                买家 {{ deal.seller_summary.reputation.buyer_positive_rate || '-' }}（{{ deal.seller_summary.reputation.buyer_positive_count || '-' }}）
              </div>
              <div v-else-if="deal.seller_summary?.reputation?.positive_rate !== undefined">
                好评率：{{ deal.seller_summary.reputation.positive_rate }}%
              </div>
              <div v-if="deal.seller_summary?.stats?.total_sampled" class="text-[11px] text-stone-600">
                抽样 {{ deal.seller_summary.stats.total_sampled }} 件（在售 {{ deal.seller_summary.stats.selling_count }} / 已售 {{ deal.seller_summary.stats.sold_count }}）·
                <span :class="deal.seller_summary.stats.digital_sold_count >= 2 ? 'text-rose-700 font-semibold' : ''">
                  手机数码：在售 {{ deal.seller_summary.stats.digital_selling_count }} / 已售 {{ deal.seller_summary.stats.digital_sold_count }}
                </span>
                <span v-if="deal.seller_summary.stats.negative_rating_count > 0" class="text-rose-700 font-semibold">
                  · 中差评 {{ deal.seller_summary.stats.negative_rating_count }}
                </span>
              </div>
              <div v-if="deal.seller_summary?.head?.introduction" class="text-stone-500">
                简介：{{ deal.seller_summary.head.introduction }}
              </div>
            </div>
            <div v-if="deal.seller_summary?.items?.length" class="pt-1 border-t border-stone-100 space-y-1">
              <div class="text-[11px] font-medium text-stone-500">主页近期在售 / 已售抽样</div>
              <div class="max-h-44 overflow-y-auto space-y-1 pr-1">
                <div
                  v-for="(it, i) in deal.seller_summary.items.slice(0, 14)"
                  :key="i"
                  class="text-[11px] text-stone-600 flex items-center justify-between gap-2"
                >
                  <span class="truncate">{{ it.title }}</span>
                  <span class="shrink-0 flex items-center gap-1">
                    <span class="text-stone-400">¥{{ it.price }}</span>
                    <span
                      class="px-1.5 py-0.5 rounded text-[10px]"
                      :class="it.status === '已售' ? 'bg-stone-100 text-stone-500' : 'bg-emerald-50 text-emerald-700'"
                    >
                      {{ it.status }}
                    </span>
                  </span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Image Lightbox -->
    <div
      v-if="zoomOpen && images.length"
      class="fixed inset-0 z-[60] bg-black/90 flex items-center justify-center p-4 select-none"
      @click.self="zoomOpen = false"
    >
      <button
        type="button"
        class="absolute top-4 right-4 w-10 h-10 rounded-full bg-white/15 hover:bg-white/25 text-white flex items-center justify-center cursor-pointer"
        @click="zoomOpen = false"
      >
        <X class="w-5 h-5" />
      </button>
      <div class="absolute top-5 left-1/2 -translate-x-1/2 px-3 py-1 rounded-full bg-black/60 text-white text-xs">
        {{ activeImgIdx + 1 }} / {{ images.length }}（键盘 ← → 切换 · Esc 关闭）
      </div>
      <button
        v-if="images.length > 1"
        type="button"
        class="absolute left-4 top-1/2 -translate-y-1/2 w-10 h-10 rounded-full bg-white/15 hover:bg-white/30 text-white flex items-center justify-center cursor-pointer"
        @click.stop="stepImage(-1)"
      >
        <ChevronLeft class="w-6 h-6" />
      </button>
      <img :src="images[activeImgIdx]" class="max-h-[88vh] max-w-[90vw] object-contain" alt="放大实拍图" />
      <button
        v-if="images.length > 1"
        type="button"
        class="absolute right-4 top-1/2 -translate-y-1/2 w-10 h-10 rounded-full bg-white/15 hover:bg-white/30 text-white flex items-center justify-center cursor-pointer"
        @click.stop="stepImage(1)"
      >
        <ChevronRight class="w-6 h-6" />
      </button>
    </div>

    <!-- Blacklist Modal -->
    <div
      v-if="blacklistModal"
      class="fixed inset-0 z-[60] bg-black/50 flex items-center justify-center p-4"
      @click.self="blacklistModal = false"
    >
      <div class="w-full max-w-md rounded-2xl bg-white p-5 space-y-4 shadow-2xl">
        <h3 class="text-base font-bold text-stone-900">拉黑卖家 {{ deal?.seller_nick || deal?.seller_id }}</h3>
        <div>
          <label class="block text-xs font-medium text-stone-600 mb-1">拉黑原因</label>
          <input
            v-model="blacklistReason"
            type="text"
            class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm"
          />
        </div>
        <label class="flex items-center gap-2 text-xs text-stone-700">
          <input v-model="dismissSellerItems" type="checkbox" class="rounded" />
          <span>同时将该卖家名下待跟进商品标为「不合适」</span>
        </label>
        <div class="flex justify-end gap-2">
          <button
            type="button"
            class="px-4 py-2 rounded-xl border border-stone-300 text-xs font-medium text-stone-700 cursor-pointer"
            @click="blacklistModal = false"
          >
            取消
          </button>
          <button
            type="button"
            class="px-4 py-2 rounded-xl bg-rose-600 text-white text-xs font-medium hover:bg-rose-700 cursor-pointer"
            @click="confirmBlacklist"
          >
            确认拉黑
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
