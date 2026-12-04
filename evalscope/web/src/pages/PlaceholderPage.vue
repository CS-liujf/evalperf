<script lang="ts" setup>
import { NButton, NResult } from 'naive-ui'
import { computed } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const title = computed(() => (typeof route.meta.title === 'string' ? route.meta.title : ''))
</script>
<template><n-result status="info" :title="title ? `${title} 尚未迁移` : '此页面暂未迁移'" description="本阶段仅实现 Performance 和性能报告详情。"><template #footer><router-link to="/performance"><n-button>返回 Performance</n-button></router-link></template></n-result></template>
