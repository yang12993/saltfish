<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { Plus, Pencil, Trash2, X } from 'lucide-vue-next';
import { api, type WatchTaskConfig } from '../../api/client';
import TagChipInput from '../../components/TagChipInput.vue';

const loading = ref(true);
const tasks = ref<WatchTaskConfig[]>([]);
const errorMsg = ref('');
const saving = ref(false);

const modalOpen = ref(false);
const editingMode = ref<'create' | 'edit'>('create');
const form = ref<WatchTaskConfig>(emptyTask());

function emptyTask(): WatchTaskConfig {
  return {
    id: '',
    name: '',
    enabled: true,
    keyword: '',
    min_price: null,
    max_price: null,
    personal_only: true,
    free_shipping: false,
    new_publish_option: '最新',
    region: '',
    decision_mode: 'ai',
    keyword_rules: [],
    account_strategy: '',
    account_state_file: '',
    must_include_any: [],
    must_include_all: [],
    exclude_words: [],
    exclude_seller_tags: ['商家', '严选'],
    cities: [],
    max_pages: 2,
    ocr_profile: '',
    exclude_pickup_only: false,
    ai_criteria: '',
  };
}

async function loadTasks() {
  loading.value = true;
  errorMsg.value = '';
  try {
    const res = await api.getTasks();
    tasks.value = res.tasks;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '加载任务失败';
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingMode.value = 'create';
  form.value = emptyTask();
  modalOpen.value = true;
}

function openEdit(t: WatchTaskConfig) {
  editingMode.value = 'edit';
  form.value = JSON.parse(JSON.stringify(t));
  modalOpen.value = true;
}

async function toggleTask(t: WatchTaskConfig) {
  try {
    await api.toggleTask(t.id, !t.enabled);
    t.enabled = !t.enabled;
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '切换失败';
  }
}

async function handleDelete(t: WatchTaskConfig) {
  if (!window.confirm(`确定删除监控任务「${t.name} (${t.id})」吗？`)) return;
  try {
    await api.deleteTask(t.id);
    await loadTasks();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '删除失败';
  }
}

async function submitForm() {
  saving.value = true;
  errorMsg.value = '';
  try {
    const payload: WatchTaskConfig = {
      ...form.value,
      min_price: form.value.min_price === ('' as unknown as number) ? null : form.value.min_price,
      max_price: form.value.max_price === ('' as unknown as number) ? null : form.value.max_price,
      max_pages: form.value.max_pages === ('' as unknown as number) ? null : form.value.max_pages,
    };
    if (editingMode.value === 'create') {
      await api.createTask(payload);
    } else {
      await api.updateTask(payload.id, payload);
    }
    modalOpen.value = false;
    await loadTasks();
  } catch (err) {
    errorMsg.value = err instanceof Error ? err.message : '保存失败';
  } finally {
    saving.value = false;
  }
}

onMounted(loadTasks);
</script>

<template>
  <div class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold text-stone-900">监控任务管理</h1>
        <p class="text-xs text-stone-500">与 watchlist.yaml 双向同步，改完即刻对手动与定时扫描生效</p>
      </div>
      <button
        type="button"
        class="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-stone-900 text-white text-sm font-medium hover:bg-stone-800 cursor-pointer"
        @click="openCreate"
      >
        <Plus class="w-4 h-4" />
        <span>新建监控任务</span>
      </button>
    </div>

    <p v-if="errorMsg" class="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2.5 text-xs text-rose-700">
      {{ errorMsg }}
    </p>

    <div v-if="loading" class="py-14 text-center text-sm text-stone-500">正在读取 watchlist.yaml...</div>

    <div v-else class="space-y-3">
      <div
        v-for="t in tasks"
        :key="t.id"
        class="bg-white rounded-2xl border border-stone-200 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
      >
        <div class="space-y-1.5 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <span class="font-bold text-stone-900 text-base">{{ t.name }}</span>
            <code class="text-[11px] px-2 py-0.5 rounded bg-stone-100 text-stone-600">{{ t.id }}</code>
            <span
              class="text-[11px] px-2 py-0.5 rounded-full font-medium"
              :class="t.enabled ? 'bg-emerald-50 text-emerald-700' : 'bg-stone-100 text-stone-500'"
            >
              {{ t.enabled ? '已启用' : '已停用' }}
            </span>
          </div>
          <div class="text-xs text-stone-600 flex flex-wrap gap-x-4 gap-y-1">
            <span>关键词：<strong>{{ t.keyword }}</strong></span>
            <span>价格：{{ t.min_price ?? 0 }} ~ {{ t.max_price ?? '不限' }} 元</span>
            <span>翻页：{{ t.max_pages ?? '默认' }} 页</span>
            <span>个人闲置：{{ t.personal_only ? '是' : '否' }}</span>
            <span>排除词：{{ t.exclude_words.length }} 个</span>
            <span>审阅模式：{{ t.decision_mode }}</span>
            <span v-if="t.exclude_pickup_only" class="text-amber-700 font-medium">过滤仅自提</span>
            <span v-if="t.ocr_profile" class="text-sky-700 font-medium">验机OCR：{{ t.ocr_profile }}</span>
          </div>
          <p v-if="t.ai_criteria" class="text-xs text-stone-400 line-clamp-2">{{ t.ai_criteria }}</p>
        </div>

        <div class="flex items-center gap-2 shrink-0">
          <button
            type="button"
            class="px-3 py-1.5 rounded-xl border text-xs font-medium cursor-pointer"
            :class="t.enabled ? 'border-stone-300 text-stone-700 hover:bg-stone-50' : 'border-emerald-300 bg-emerald-50 text-emerald-800'"
            @click="toggleTask(t)"
          >
            {{ t.enabled ? '停用' : '启用' }}
          </button>
          <button
            type="button"
            class="p-2 rounded-xl border border-stone-200 text-stone-700 hover:bg-stone-100 cursor-pointer"
            title="编辑"
            @click="openEdit(t)"
          >
            <Pencil class="w-4 h-4" />
          </button>
          <button
            type="button"
            class="p-2 rounded-xl border border-rose-200 text-rose-600 hover:bg-rose-50 cursor-pointer"
            title="删除"
            @click="handleDelete(t)"
          >
            <Trash2 class="w-4 h-4" />
          </button>
        </div>
      </div>
    </div>

    <!-- Edit Modal -->
    <div
      v-if="modalOpen"
      class="fixed inset-0 z-50 bg-black/50 flex justify-end"
      @click.self="modalOpen = false"
    >
      <div class="w-full max-w-2xl bg-white h-full overflow-y-auto p-5 sm:p-6 space-y-4 shadow-2xl">
        <div class="flex items-center justify-between pb-3 border-b border-stone-200">
          <h2 class="text-base font-bold text-stone-900">
            {{ editingMode === 'create' ? '新建监控任务' : `编辑任务：${form.id}` }}
          </h2>
          <button type="button" class="p-1.5 text-stone-400 hover:text-stone-700 cursor-pointer" @click="modalOpen = false">
            <X class="w-5 h-5" />
          </button>
        </div>

        <form class="space-y-4" @submit.prevent="submitForm">
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label class="block text-xs font-medium text-stone-700 mb-1">任务 ID（英文/数字/短横线）</label>
              <input
                v-model="form.id"
                :disabled="editingMode === 'edit'"
                required
                placeholder="例如 iphone-se3-overseas"
                class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm disabled:bg-stone-100"
              />
            </div>
            <div>
              <label class="block text-xs font-medium text-stone-700 mb-1">显示名称</label>
              <input v-model="form.name" required class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm" />
            </div>
            <div>
              <label class="block text-xs font-medium text-stone-700 mb-1">闲鱼搜索关键词</label>
              <input v-model="form.keyword" required class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm" />
            </div>
            <div class="grid grid-cols-3 gap-2">
              <div>
                <label class="block text-xs font-medium text-stone-700 mb-1">最低价</label>
                <input v-model.number="form.min_price" type="number" class="w-full rounded-xl border border-stone-300 px-2.5 py-2 text-sm" />
              </div>
              <div>
                <label class="block text-xs font-medium text-stone-700 mb-1">最高价</label>
                <input v-model.number="form.max_price" type="number" class="w-full rounded-xl border border-stone-300 px-2.5 py-2 text-sm" />
              </div>
              <div>
                <label class="block text-xs font-medium text-stone-700 mb-1">最大页数</label>
                <input v-model.number="form.max_pages" type="number" min="1" class="w-full rounded-xl border border-stone-300 px-2.5 py-2 text-sm" />
              </div>
            </div>
            <div>
              <label class="block text-xs font-medium text-stone-700 mb-1">发布时间筛选</label>
              <select v-model="form.new_publish_option" class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm bg-white">
                <option value="">不限</option>
                <option value="最新">最新</option>
                <option value="1天内">1天内</option>
                <option value="3天内">3天内</option>
                <option value="7天内">7天内</option>
              </select>
            </div>
            <div>
              <label class="block text-xs font-medium text-stone-700 mb-1">审阅模式</label>
              <select v-model="form.decision_mode" class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm bg-white">
                <option value="ai">ai（Antigravity 多模态图文审阅）</option>
                <option value="keyword">keyword（纯规则自动判定）</option>
              </select>
            </div>
            <div>
              <label class="block text-xs font-medium text-stone-700 mb-1">本地验机 OCR 模板 (ocr_profile)</label>
              <select v-model="form.ocr_profile" class="w-full rounded-xl border border-stone-300 px-3 py-2 text-sm bg-white">
                <option value="">不启用（通用/非苹果品类）</option>
                <option value="apple_phone">apple_phone（爱思/沙漏/关于本机/电池与未知部件）</option>
              </select>
            </div>
          </div>

          <div class="flex flex-wrap gap-4 pt-1">
            <label class="inline-flex items-center gap-2 text-xs font-medium text-stone-700">
              <input v-model="form.enabled" type="checkbox" class="rounded" />
              <span>启用监控</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs font-medium text-stone-700">
              <input v-model="form.personal_only" type="checkbox" class="rounded" />
              <span>仅看个人闲置</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs font-medium text-stone-700">
              <input v-model="form.free_shipping" type="checkbox" class="rounded" />
              <span>仅看包邮</span>
            </label>
            <label class="inline-flex items-center gap-2 text-xs font-medium text-stone-700">
              <input v-model="form.exclude_pickup_only" type="checkbox" class="rounded" />
              <span>过滤仅限自提 / 不邮寄</span>
            </label>
          </div>

          <TagChipInput v-model="form.must_include_any" label="必须包含任一词 (must_include_any)" />
          <TagChipInput v-model="form.exclude_words" label="硬排除黑名单词 (exclude_words)" />
          <TagChipInput v-model="form.exclude_seller_tags" label="排除卖家标签 (exclude_seller_tags)" />
          <TagChipInput v-model="form.cities" label="限定城市（留空不限）" />

          <div>
            <label class="block text-xs font-medium text-stone-700 mb-1">AI 图文审阅标准 (ai_criteria)</label>
            <textarea
              v-model="form.ai_criteria"
              rows="7"
              class="w-full rounded-xl border border-stone-300 px-3 py-2 text-xs font-mono leading-relaxed"
            />
          </div>

          <div class="flex justify-end gap-2 pt-2 border-t border-stone-100">
            <button
              type="button"
              class="px-4 py-2 rounded-xl border border-stone-300 text-sm text-stone-700 cursor-pointer"
              @click="modalOpen = false"
            >
              取消
            </button>
            <button
              type="submit"
              :disabled="saving"
              class="px-5 py-2 rounded-xl bg-stone-900 text-white text-sm font-medium hover:bg-stone-800 disabled:opacity-50 cursor-pointer"
            >
              {{ saving ? '正在校验并保存...' : '保存到 watchlist.yaml' }}
            </button>
          </div>
        </form>
      </div>
    </div>
  </div>
</template>
