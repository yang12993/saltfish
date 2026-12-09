<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { Bell, Send, Trash2, KeyRound, Save } from 'lucide-vue-next';
import { api, type SettingsPayload } from '../../api/client';

const loading = ref(true);
const settings = ref<SettingsPayload | null>(null);
const cleaningCache = ref(false);
const wecomUrlInput = ref('');
const currentPwd = ref('');
const newPwd = ref('');
const msg = ref('');
const err = ref('');

async function loadSettings() {
  loading.value = true;
  try {
    settings.value = await api.getSettings();
  } catch (e) {
    err.value = e instanceof Error ? e.message : '加载配置失败';
  } finally {
    loading.value = false;
  }
}

async function saveRuntimeSettings() {
  if (!settings.value) return;
  err.value = '';
  msg.value = '';
  try {
    const res = await api.updateSettings({
      accounts: settings.value.accounts,
      scraping: settings.value.scraping,
      guard: settings.value.guard,
      notification: {
        windows_toast: settings.value.notification.windows_toast,
        pcurl_to_mobile: settings.value.notification.pcurl_to_mobile,
        no_proxy: settings.value.notification.no_proxy,
        wecom_scripts_mode: settings.value.notification.wecom_scripts_mode,
        verify_available_before_notify: settings.value.notification.verify_available_before_notify,
        min_notify_score: settings.value.notification.min_notify_score ?? 8,
      },
      storage: settings.value.storage
        ? { candidate_retention_days: settings.value.storage.candidate_retention_days }
        : undefined,
      ocr: settings.value.ocr
        ? {
            enabled: settings.value.ocr.enabled,
            auto_filter_hard_defects: settings.value.ocr.auto_filter_hard_defects,
            strict_camera_defect: settings.value.ocr.strict_camera_defect,
            max_images_to_scan: settings.value.ocr.max_images_to_scan,
            device: settings.value.ocr.device ?? 'auto',
            preprocess_images: settings.value.ocr.preprocess_images ?? true,
          }
        : undefined,
      maintenance: settings.value.maintenance
        ? {
            auto_prune_sold_on_scan: settings.value.maintenance.auto_prune_sold_on_scan,
            sold_check_interval_hours: settings.value.maintenance.sold_check_interval_hours,
            sold_check_batch_size: settings.value.maintenance.sold_check_batch_size,
            cleanup_expired_images: settings.value.maintenance.cleanup_expired_images,
          }
        : undefined,
    });
    settings.value = res.settings;
    msg.value = '运行参数已验证并保存到 config.yaml';
  } catch (e) {
    err.value = e instanceof Error ? e.message : '保存失败';
  }
}

async function cleanupCacheNow() {
  if (!settings.value) return;
  cleaningCache.value = true;
  err.value = '';
  msg.value = '';
  try {
    const days = settings.value.storage?.candidate_retention_days ?? 14;
    const res = await api.cleanupCache(days, false);
    settings.value.storage = res.storage;
    msg.value = `缓存清理完成（保留近 ${res.result.retention_days} 天及全部已推荐商品图片）：删除 ${res.result.removed_dirs} 个目录 / ${res.result.removed_files} 个文件，释放 ${res.result.freed_mb} MB（当前占用 ${res.result.after_mb} MB）。`;
  } catch (e) {
    err.value = e instanceof Error ? e.message : '清理缓存失败';
  } finally {
    cleaningCache.value = false;
  }
}

async function bindWecom() {
  if (!wecomUrlInput.value.trim()) return;
  err.value = '';
  msg.value = '';
  try {
    const res = await api.bindWecom(wecomUrlInput.value.trim(), true);
    wecomUrlInput.value = '';
    msg.value = `企微机器人绑定完成（${res.masked_url}），测试推送：${res.test_result?.ok ? '成功' : res.test_result?.error || '失败'}`;
    await loadSettings();
  } catch (e) {
    err.value = e instanceof Error ? e.message : '绑定失败';
  }
}

async function testWecom() {
  err.value = '';
  msg.value = '';
  try {
    const res = await api.testWecom();
    if (res.ok) {
      msg.value = '企业微信测试卡片发送成功！';
    } else {
      err.value = res.error || '发送测试失败';
    }
  } catch (e) {
    err.value = e instanceof Error ? e.message : '测试失败';
  }
}

async function unbindWecom() {
  if (!window.confirm('确定解绑当前企业微信机器人 Webhook 吗？')) return;
  try {
    await api.unbindWecom();
    msg.value = '已解绑企业微信 Webhook';
    await loadSettings();
  } catch (e) {
    err.value = e instanceof Error ? e.message : '解绑失败';
  }
}

async function updatePassword() {
  err.value = '';
  msg.value = '';
  try {
    await api.changePassword(currentPwd.value, newPwd.value);
    currentPwd.value = '';
    newPwd.value = '';
    msg.value = '本地 Web 登录密码已更新';
  } catch (e) {
    err.value = e instanceof Error ? e.message : '修改密码失败';
  }
}

onMounted(loadSettings);
</script>

<template>
  <div class="space-y-5">
    <div>
      <h1 class="text-xl font-bold text-stone-900">通知与系统配置</h1>
      <p class="text-xs text-stone-500">管理企业微信 Webhook 绑定、话术推送模式、采集/风控参数与 Web 访问密码</p>
    </div>

    <div v-if="msg" class="rounded-xl bg-emerald-50 border border-emerald-200 px-3.5 py-2.5 text-xs text-emerald-800">{{ msg }}</div>
    <div v-if="err" class="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2.5 text-xs text-rose-700">{{ err }}</div>

    <div v-if="loading" class="py-12 text-center text-sm text-stone-400">正在加载 config.yaml...</div>

    <template v-else-if="settings">
      <!-- WeCom Binding -->
      <section class="bg-white rounded-2xl border border-stone-200 p-4 sm:p-5 space-y-4">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2">
            <Bell class="w-4 h-4 text-amber-600" />
            <h2 class="text-sm font-bold text-stone-900">企业微信群机器人推送</h2>
          </div>
          <span
            class="text-xs px-2.5 py-0.5 rounded-full font-medium"
            :class="settings.notification.wecom_bound ? 'bg-emerald-50 text-emerald-700' : 'bg-stone-100 text-stone-500'"
          >
            {{ settings.notification.wecom_bound ? `已绑定 (${settings.notification.wecom_masked_url})` : '未绑定' }}
          </span>
        </div>

        <div class="flex flex-col sm:flex-row gap-2">
          <input
            v-model="wecomUrlInput"
            type="text"
            placeholder="输入新的 Webhook：https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..."
            class="flex-1 rounded-xl border border-stone-300 px-3 py-2 text-xs"
          />
          <button
            type="button"
            class="px-4 py-2 rounded-xl bg-stone-900 text-white text-xs font-medium hover:bg-stone-800 cursor-pointer"
            @click="bindWecom"
          >
            绑定并发送测试
          </button>
          <button
            v-if="settings.notification.wecom_bound"
            type="button"
            class="inline-flex items-center justify-center gap-1 px-3.5 py-2 rounded-xl border border-stone-300 text-xs text-stone-700 hover:bg-stone-100 cursor-pointer"
            @click="testWecom"
          >
            <Send class="w-3.5 h-3.5" />
            <span>测试推送</span>
          </button>
          <button
            v-if="settings.notification.wecom_bound"
            type="button"
            class="inline-flex items-center justify-center gap-1 px-3 py-2 rounded-xl border border-rose-200 text-xs text-rose-600 hover:bg-rose-50 cursor-pointer"
            @click="unbindWecom"
          >
            <Trash2 class="w-3.5 h-3.5" />
            <span>解绑</span>
          </button>
        </div>

        <div class="space-y-2 pt-2 border-t border-stone-100">
          <div class="text-xs font-semibold text-stone-700">企微卡片话术展示模式 (wecom_scripts_mode)</div>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <label
              v-for="opt in [
                { v: 'inline', t: 'inline（推荐）', d: '卡片末尾紧缩 2 行引用展示，不占屏' },
                { v: 'split', t: 'split（手机易复制）', d: '主卡片精简，紧跟一条纯文本话术消息' },
                { v: 'log_only', t: 'log_only（极简卡片）', d: '卡片仅提示看本地工作台或 recommended.md' },
              ]"
              :key="opt.v"
              class="rounded-xl border p-3 cursor-pointer transition"
              :class="
                settings.notification.wecom_scripts_mode === opt.v
                  ? 'border-amber-500 bg-amber-50/60'
                  : 'border-stone-200 hover:bg-stone-50'
              "
            >
              <div class="flex items-center gap-2">
                <input v-model="settings.notification.wecom_scripts_mode" type="radio" :value="opt.v" />
                <span class="text-xs font-semibold text-stone-900">{{ opt.t }}</span>
              </div>
              <p class="text-[11px] text-stone-500 mt-1">{{ opt.d }}</p>
            </label>
          </div>
        </div>

        <div class="flex flex-wrap gap-5 pt-1 items-center">
          <label class="inline-flex items-center gap-2 text-xs text-stone-700">
            <input v-model="settings.notification.windows_toast" type="checkbox" class="rounded" />
            <span>开启 Windows 桌面右下角 Toast 弹窗</span>
          </label>
          <label class="inline-flex items-center gap-2 text-xs text-stone-700">
            <input v-model="settings.notification.pcurl_to_mobile" type="checkbox" class="rounded" />
            <span>自动转换闲鱼手机端直达链接</span>
          </label>
          <label class="inline-flex items-center gap-2 text-xs text-stone-700">
            <input v-model="settings.notification.verify_available_before_notify" type="checkbox" class="rounded" />
            <span>推送通知前实时复核商品是否在售（防止审阅期间被秒拍）</span>
          </label>
          <div class="inline-flex items-center gap-2 text-xs text-stone-700">
            <span>企微与弹窗最低推送评分（0=不限）</span>
            <input
              v-model.number="settings.notification.min_notify_score"
              type="number"
              min="0"
              max="10"
              class="w-16 rounded-lg border border-stone-300 px-2 py-1 text-xs"
            />
          </div>
        </div>
      </section>

      <!-- Scraping & Account & Guard Params -->
      <section class="bg-white rounded-2xl border border-stone-200 p-4 sm:p-5 space-y-4">
        <h2 class="text-sm font-bold text-stone-900">采集与熔断运行参数 (config.yaml)</h2>
        <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
          <div>
            <label class="block text-stone-600 mb-1">账号池策略</label>
            <select v-model="settings.accounts.strategy" class="w-full rounded-xl border border-stone-300 px-3 py-2 bg-white">
              <option value="auto">auto（优先小号池，否则 Profile）</option>
              <option value="rotate">rotate（多小号轮换）</option>
              <option value="fixed">fixed（固定首个小号）</option>
              <option value="guest">guest（纯匿名访客）</option>
            </select>
          </div>
          <div>
            <label class="block text-stone-600 mb-1">每任务常规有效候选目标</label>
            <input v-model.number="settings.scraping.max_detail_per_task" type="number" min="1" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">高价值弹性追加上限（件）</label>
            <input v-model.number="settings.scraping.high_value_burst_extra" type="number" min="0" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">单任务详情请求硬上限（防风控）</label>
            <input v-model.number="settings.scraping.max_detail_requests_per_task" type="number" min="1" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">每商品保存实拍图上限</label>
            <input v-model.number="settings.scraping.max_images_per_item" type="number" min="0" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">卖家画像缓存 TTL (秒)</label>
            <input v-model.number="settings.scraping.seller_profile_ttl_sec" type="number" min="0" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">连续失败熔断阈值 (次)</label>
            <input v-model.number="settings.guard.failure_threshold" type="number" min="1" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">熔断暂停时长 (秒)</label>
            <input v-model.number="settings.guard.pause_seconds" type="number" min="60" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div v-if="settings.storage">
            <label class="block text-stone-600 mb-1">淘汰品图片缓存保留天数（0=不清理）</label>
            <input v-model.number="settings.storage.candidate_retention_days" type="number" min="0" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">默认保底抓取页数</label>
            <input v-model.number="settings.scraping.max_pages_per_task" type="number" min="1" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">高峰/隔夜弹性加翻页数上限</label>
            <input v-model.number="settings.scraping.adaptive_extra_pages" type="number" min="0" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div>
            <label class="block text-stone-600 mb-1">弹性扩页新商品占比阈值 (0~1)</label>
            <input v-model.number="settings.scraping.adaptive_page_new_ratio" type="number" min="0" max="1" step="0.05" class="w-full rounded-xl border border-stone-300 px-3 py-2" />
          </div>
          <div class="flex items-end pb-1">
            <label class="inline-flex items-center gap-2 text-xs text-stone-700">
              <input v-model="settings.scraping.recheck_price_drops" type="checkbox" class="rounded" />
              <span>降价回捞（超预算旧商品降价入区后自动重审）</span>
            </label>
          </div>
        </div>

        <div v-if="settings.maintenance" class="pt-3 border-t border-stone-100 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span class="text-xs font-semibold text-stone-700">已售/下架推荐商品自动清理</span>
            <span v-if="settings.maintenance.last_sold_prune_at" class="text-[11px] text-stone-500">
              上次巡检：{{ settings.maintenance.last_sold_prune_at }}
            </span>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs items-center">
            <label class="inline-flex items-center gap-2 text-stone-700">
              <input v-model="settings.maintenance.auto_prune_sold_on_scan" type="checkbox" class="rounded" />
              <span>随定时扫描自动分批巡检已售商品</span>
            </label>
            <label class="inline-flex items-center gap-2 text-stone-700">
              <input v-model="settings.maintenance.cleanup_expired_images" type="checkbox" class="rounded" />
              <span>确认已售时自动释放本地图片缓存</span>
            </label>
            <div class="grid grid-cols-2 gap-2">
              <div>
                <label class="block text-stone-600 mb-1">巡检冷却(小时)</label>
                <input v-model.number="settings.maintenance.sold_check_interval_hours" type="number" min="0" step="0.5" class="w-full rounded-xl border border-stone-300 px-2.5 py-1.5" />
              </div>
              <div>
                <label class="block text-stone-600 mb-1">单批上限(件)</label>
                <input v-model.number="settings.maintenance.sold_check_batch_size" type="number" min="1" class="w-full rounded-xl border border-stone-300 px-2.5 py-1.5" />
              </div>
            </div>
          </div>
        </div>

        <div v-if="settings.ocr" class="pt-3 border-t border-stone-100 space-y-2.5">
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-xs font-semibold text-stone-700">本地 OCR 验机报告解析 (RapidOCR / ONNX)</span>
            <span
              v-if="settings.ocr.runtime?.provider"
              class="text-[10px] px-2 py-0.5 rounded-full font-mono"
              :class="settings.ocr.runtime.is_gpu ? 'bg-emerald-50 text-emerald-700' : 'bg-stone-100 text-stone-600'"
            >
              当前引擎: {{ settings.ocr.runtime.provider }}{{ settings.ocr.runtime.is_gpu ? ' (GPU)' : ' (CPU)' }}
            </span>
          </div>
          <div class="flex flex-wrap gap-5 items-center">
            <label class="inline-flex items-center gap-2 text-xs text-stone-700">
              <input v-model="settings.ocr.enabled" type="checkbox" class="rounded" />
              <span>启用本地 OCR 解析（仅对配置了 ocr_profile 的任务生效）</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs text-stone-700">
              <input v-model="settings.ocr.auto_filter_hard_defects" type="checkbox" class="rounded" />
              <span>命中硬伤红线时自动拦截（换屏/国行/有锁/主板指纹异常）</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs text-stone-700">
              <input v-model="settings.ocr.strict_camera_defect" type="checkbox" class="rounded" />
              <span>严格模式：前后摄像头异常/生产日期异常也直接硬拦截</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs text-stone-700">
              <input v-model="settings.ocr.preprocess_images" type="checkbox" class="rounded" />
              <span>自适应图像预处理（EXIF 校正 / 缩放 / 暗光与失焦增强）</span>
            </label>
            <div class="inline-flex items-center gap-2 text-xs text-stone-700">
              <span>推理设备</span>
              <select v-model="settings.ocr.device" class="rounded-lg border border-stone-300 px-2 py-1 text-xs">
                <option value="auto">auto（优先 GPU，自动降级 CPU）</option>
                <option value="gpu">gpu（优先 CUDA / DirectML）</option>
                <option value="cpu">cpu（强制 CPU）</option>
              </select>
            </div>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3 pt-1">
          <button
            type="button"
            class="inline-flex items-center gap-1.5 px-5 py-2 rounded-xl bg-stone-900 text-white text-xs font-medium hover:bg-stone-800 cursor-pointer"
            @click="saveRuntimeSettings"
          >
            <Save class="w-4 h-4" />
            <span>保存运行与通知参数</span>
          </button>

          <div v-if="settings.storage" class="flex flex-wrap items-center gap-2.5 text-xs text-stone-600">
            <span>
              当前图片缓存：<b>{{ settings.storage.total_mb ?? 0 }} MB</b>（{{ settings.storage.run_dirs ?? 0 }} 轮 / {{ settings.storage.file_count ?? 0 }} 文件）
            </span>
            <button
              type="button"
              :disabled="cleaningCache"
              class="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-stone-300 text-xs text-stone-700 hover:bg-stone-100 disabled:opacity-50 cursor-pointer"
              @click="cleanupCacheNow"
            >
              <Trash2 class="w-3.5 h-3.5" />
              <span>{{ cleaningCache ? '清理中...' : '清理过期淘汰缓存' }}</span>
            </button>
          </div>
        </div>
      </section>

      <!-- Web Password -->
      <section class="bg-white rounded-2xl border border-stone-200 p-4 sm:p-5 space-y-3">
        <div class="flex items-center gap-2">
          <KeyRound class="w-4 h-4 text-stone-700" />
          <h2 class="text-sm font-bold text-stone-900">修改本地 Web 访问密码</h2>
        </div>
        <form class="flex flex-col sm:flex-row gap-2.5" @submit.prevent="updatePassword">
          <input
            v-model="currentPwd"
            type="password"
            required
            placeholder="当前密码"
            class="flex-1 rounded-xl border border-stone-300 px-3 py-2 text-xs"
          />
          <input
            v-model="newPwd"
            type="password"
            required
            placeholder="新密码（至少 4 位）"
            class="flex-1 rounded-xl border border-stone-300 px-3 py-2 text-xs"
          />
          <button
            type="submit"
            class="px-4 py-2 rounded-xl bg-stone-900 text-white text-xs font-medium hover:bg-stone-800 cursor-pointer"
          >
            更新密码
          </button>
        </form>
      </section>
    </template>
  </div>
</template>
