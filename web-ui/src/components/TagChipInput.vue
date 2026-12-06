<script setup lang="ts">
import { ref } from 'vue';
import { X, Plus } from 'lucide-vue-next';

const props = defineProps<{
  modelValue: string[];
  label: string;
  placeholder?: string;
}>();

const emit = defineEmits<{
  'update:modelValue': [value: string[]];
}>();

const draft = ref('');

function addTokens(raw: string) {
  const parts = raw
    .split(/[,，\n\r]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  if (!parts.length) return;
  const existing = new Set(props.modelValue);
  const next = [...props.modelValue];
  for (const p of parts) {
    if (!existing.has(p)) {
      existing.add(p);
      next.push(p);
    }
  }
  emit('update:modelValue', next);
  draft.value = '';
}

function removeIdx(idx: number) {
  const next = props.modelValue.filter((_, i) => i !== idx);
  emit('update:modelValue', next);
}

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' || e.key === ',') {
    e.preventDefault();
    addTokens(draft.value);
  }
}
</script>

<template>
  <div class="space-y-1.5">
    <div class="flex items-center justify-between">
      <label class="text-xs font-medium text-stone-700">{{ label }}</label>
      <span class="text-[11px] text-stone-400">{{ modelValue.length }} 项</span>
    </div>
    <div class="rounded-xl border border-stone-300 bg-white p-2 space-y-2">
      <div v-if="modelValue.length" class="flex flex-wrap gap-1.5 max-h-32 overflow-y-auto">
        <span
          v-for="(tag, idx) in modelValue"
          :key="`${tag}-${idx}`"
          class="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-stone-100 text-stone-800 text-xs"
        >
          <span>{{ tag }}</span>
          <button
            type="button"
            class="text-stone-400 hover:text-rose-600 cursor-pointer"
            @click="removeIdx(idx)"
          >
            <X class="w-3 h-3" />
          </button>
        </span>
      </div>
      <div class="flex gap-1.5">
        <input
          v-model="draft"
          type="text"
          :placeholder="placeholder || '输入后按回车或逗号添加（支持逗号批量粘贴）'"
          class="flex-1 text-xs px-2 py-1 focus:outline-none"
          @keydown="handleKeydown"
        />
        <button
          type="button"
          class="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-stone-100 hover:bg-stone-200 text-xs text-stone-700 cursor-pointer"
          @click="addTokens(draft)"
        >
          <Plus class="w-3.5 h-3.5" />
          <span>添加</span>
        </button>
      </div>
    </div>
  </div>
</template>
