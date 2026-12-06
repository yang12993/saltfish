<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { Trash2, ShieldAlert, RotateCcw, Plus } from 'lucide-vue-next';
import { api, type BlacklistEntry, type GuardState } from '../../api/client';
import { formatRelativeTime } from '../../utils/format';

const activeTab = ref<'blacklist' | 'guard'>('blacklist');
const blKind = ref<'' | 'seller' | 'item'>('');
const blSearch = ref('');
const blacklist = ref<BlacklistEntry[]>([]);
const guardStates = ref<GuardState[]>([]);

const newKind = ref<'seller' | 'item'>('seller');
const newValue = ref('');
const newReason = ref('');
const msg = ref('');
const err = ref('');

async function loadAll() {
  err.value = '';
  try {
    const [blRes, gdRes] = await Promise.all([
      api.getBlacklist(blKind.value || undefined, blSearch.value.trim() || undefined),
      api.getGuard(),
    ]);
    blacklist.value = blRes.items;
    guardStates.value = gdRes.states;
  } catch (e) {
    err.value = e instanceof Error ? e.message : '加载失败';
  }
}

async function addEntry() {
  if (!newValue.value.trim()) return;
  err.value = '';
  msg.value = '';
  try {
    await api.addBlacklist(newKind.value, newValue.value.trim(), newReason.value.trim());
    newValue.value = '';
    newReason.value = '';
    msg.value = '已加入黑名单';
    await loadAll();
  } catch (e) {
    err.value = e instanceof Error ? e.message : '添加失败';
  }
}

async function removeEntry(item: BlacklistEntry) {
  try {
    await api.deleteBlacklist(item.kind, item.value);
    await loadAll();
  } catch (e) {
    err.value = e instanceof Error ? e.message : '移除失败';
  }
}

async function resetGuard(taskId?: string) {
  err.value = '';
  msg.value = '';
  try {
    const res = await api.resetGuard(taskId);
    msg.value = `已重置熔断状态（清理 ${res.cleared} 条记录）`;
    await loadAll();
  } catch (e) {
    err.value = e instanceof Error ? e.message : '重置失败';
  }
}

onMounted(loadAll);
</script>

<template>
  <div class="space-y-4">
    <div>
      <h1 class="text-xl font-bold text-stone-900">黑名单与熔断中心</h1>
      <p class="text-xs text-stone-500">管理职业贩子/问题商品黑名单，以及 FailureGuard 连续失败熔断保护</p>
    </div>

    <div class="flex gap-2">
      <button
        type="button"
        class="px-4 py-2 rounded-xl text-xs font-medium cursor-pointer"
        :class="activeTab === 'blacklist' ? 'bg-stone-900 text-white' : 'bg-white border border-stone-200 text-stone-700'"
        @click="activeTab = 'blacklist'"
      >
        黑名单管理 ({{ blacklist.length }})
      </button>
      <button
        type="button"
        class="px-4 py-2 rounded-xl text-xs font-medium cursor-pointer"
        :class="activeTab === 'guard' ? 'bg-stone-900 text-white' : 'bg-white border border-stone-200 text-stone-700'"
        @click="activeTab = 'guard'"
      >
        FailureGuard 熔断状态 ({{ guardStates.length }})
      </button>
    </div>

    <div v-if="msg" class="rounded-xl bg-emerald-50 border border-emerald-200 px-3.5 py-2 text-xs text-emerald-800">{{ msg }}</div>
    <div v-if="err" class="rounded-xl bg-rose-50 border border-rose-200 px-3.5 py-2 text-xs text-rose-700">{{ err }}</div>

    <!-- Blacklist Tab -->
    <div v-if="activeTab === 'blacklist'" class="space-y-4">
      <form class="bg-white rounded-2xl border border-stone-200 p-4 flex flex-col sm:flex-row gap-2.5" @submit.prevent="addEntry">
        <select v-model="newKind" class="rounded-xl border border-stone-300 px-3 py-2 text-xs bg-white">
          <option value="seller">卖家 ID / 昵称</option>
          <option value="item">商品 ID</option>
        </select>
        <input
          v-model="newValue"
          required
          placeholder="输入卖家 ID、昵称或商品 ID"
          class="flex-1 rounded-xl border border-stone-300 px-3 py-2 text-xs"
        />
        <input
          v-model="newReason"
          placeholder="拉黑原因（例如：职业回收机商）"
          class="flex-1 rounded-xl border border-stone-300 px-3 py-2 text-xs"
        />
        <button
          type="submit"
          class="inline-flex items-center justify-center gap-1 px-4 py-2 rounded-xl bg-stone-900 text-white text-xs font-medium cursor-pointer"
        >
          <Plus class="w-4 h-4" />
          <span>加入黑名单</span>
        </button>
      </form>

      <div class="bg-white rounded-2xl border border-stone-200 p-4 space-y-3">
        <div class="flex flex-wrap gap-2">
          <select v-model="blKind" class="rounded-xl border border-stone-200 px-3 py-1.5 text-xs bg-white" @change="loadAll">
            <option value="">全部类型</option>
            <option value="seller">仅卖家</option>
            <option value="item">仅商品</option>
          </select>
          <input
            v-model="blSearch"
            placeholder="过滤关键词"
            class="flex-1 min-w-44 rounded-xl border border-stone-200 px-3 py-1.5 text-xs"
            @keyup.enter="loadAll"
          />
          <button
            type="button"
            class="px-3 py-1.5 rounded-xl bg-stone-100 text-xs text-stone-700 cursor-pointer"
            @click="loadAll"
          >
            筛选
          </button>
        </div>

        <div v-if="!blacklist.length" class="py-8 text-center text-xs text-stone-400">暂无黑名单记录</div>
        <div v-else class="divide-y divide-stone-100">
          <div v-for="b in blacklist" :key="`${b.kind}-${b.value}`" class="py-2.5 flex items-center justify-between gap-3">
            <div class="min-w-0">
              <div class="flex items-center gap-2">
                <span
                  class="text-[10px] px-2 py-0.5 rounded-full font-semibold"
                  :class="b.kind === 'seller' ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-800'"
                >
                  {{ b.kind === 'seller' ? '卖家' : '商品' }}
                </span>
                <code class="text-xs font-semibold text-stone-900">{{ b.value }}</code>
              </div>
              <div class="text-xs text-stone-500 mt-0.5">
                {{ b.reason || '无备注' }} · {{ formatRelativeTime(b.created_at) }}
              </div>
            </div>
            <button
              type="button"
              class="p-1.5 rounded-lg text-rose-600 hover:bg-rose-50 cursor-pointer"
              title="移出黑名单"
              @click="removeEntry(b)"
            >
              <Trash2 class="w-4 h-4" />
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- FailureGuard Tab -->
    <div v-else class="bg-white rounded-2xl border border-stone-200 p-4 space-y-3">
      <div class="flex items-center justify-between">
        <span class="text-xs text-stone-500">连续失败 2 次将触发 2 小时熔断暂停；更新 Cookie 后会自动清理</span>
        <button
          type="button"
          class="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-stone-900 text-white text-xs font-medium cursor-pointer"
          @click="resetGuard()"
        >
          <RotateCcw class="w-3.5 h-3.5" />
          <span>全部重置</span>
        </button>
      </div>

      <div v-if="!guardStates.length" class="py-8 text-center text-xs text-emerald-700 bg-emerald-50/60 rounded-xl">
        所有监控任务当前均无连续失败或熔断记录，运行健康。
      </div>
      <div v-else class="divide-y divide-stone-100">
        <div v-for="g in guardStates" :key="g.task_id" class="py-3 flex items-center justify-between gap-3">
          <div class="space-y-0.5">
            <div class="flex items-center gap-2">
              <ShieldAlert class="w-4 h-4 text-amber-600" />
              <span class="text-sm font-semibold text-stone-900">{{ g.task_id }}</span>
              <span
                class="text-[11px] px-2 py-0.5 rounded-full"
                :class="g.paused_until ? 'bg-rose-50 text-rose-700' : 'bg-amber-50 text-amber-800'"
              >
                {{ g.paused_until ? `熔断至 ${g.paused_until}` : `失败计数 ${g.consecutive_failures}` }}
              </span>
            </div>
            <div class="text-xs text-stone-500">最后原因：{{ g.last_reason || '-' }}</div>
          </div>
          <button
            type="button"
            class="px-3 py-1.5 rounded-xl border border-stone-300 text-xs text-stone-700 hover:bg-stone-100 cursor-pointer"
            @click="resetGuard(g.task_id)"
          >
            重置
          </button>
        </div>
      </div>
    </div>
  </div>
</template>
