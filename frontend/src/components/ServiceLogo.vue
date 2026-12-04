<script setup>
/**
 * 服务 logo 头像
 *
 * 外观规范：
 *   容器  圆角方形，圆角 = 尺寸 × 30%（40px 时为 12px）
 *   留白  内边距 = 尺寸 × 15%，保证不同 logo 的视觉重量一致
 *   背景  纯白，1px 描边，与卡片底色区分
 *   图像  等比缩放不裁切（object-fit: contain），不做单色化以保留品牌识别
 */
import { computed } from 'vue'
import { initialsOf, logoOf } from '../logos'

const props = defineProps({
  id: { type: String, required: true },
  name: { type: String, default: '' },
  size: { type: Number, default: 40 },
})

const entry = computed(() => logoOf(props.id))
const radius = computed(() => Math.round(props.size * 0.3))
const pad = computed(() => Math.round(props.size * 0.15))
const failed = computed(() => false)
const fallbackText = computed(() => initialsOf(props.name || props.id))
</script>

<template>
  <span
    class="logo"
    :style="{
      width: size + 'px', height: size + 'px',
      borderRadius: radius + 'px', padding: pad + 'px',
    }"
    :title="entry ? (entry.kind === 'official' ? entry.source : '仓库未提供 logo，使用字标') : '未收录'"
  >
    <img v-if="entry" :src="entry.src" :alt="name || id" loading="lazy" draggable="false" />
    <span v-else class="mono-text" :style="{ fontSize: Math.round(size * 0.36) + 'px' }">
      {{ fallbackText }}
    </span>
  </span>
</template>

<style scoped>
.logo {
  display: inline-grid;
  place-items: center;
  background: #fff;
  border: 1px solid var(--line);
  flex: none;
  overflow: hidden;
  box-sizing: content-box;
}
.logo img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}
.mono-text {
  font-family: var(--font-sans);
  font-weight: 600;
  color: var(--ink-2);
  line-height: 1;
}
</style>
