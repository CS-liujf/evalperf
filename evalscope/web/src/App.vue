<script lang="ts" setup>
import { onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NConfigProvider, NMessageProvider, NDialogProvider, NGlobalStyle, NButton, NDivider, NFlex, NIcon, NLayout, NLayoutHeader, darkTheme } from 'naive-ui'
import { Book, DocumentText, Flask, Moon, Speedometer, StatsChart, Sunny } from '@vicons/ionicons-v5'
import type { Component } from 'vue'
import { dark, rootPath, toggleTheme } from './state'
import { api } from './api/client'
import type { ConfigResponse } from './api/generated/contracts'
const route = useRoute()
const router = useRouter()
// Same five sections as the original dashboard; only Performance is implemented so far.
const navItems: Array<{ to: string; label: string; icon: Component }> = [
  { to: '/dashboard', label: 'Dashboard', icon: StatsChart },
  { to: '/reports', label: 'Evaluations', icon: DocumentText },
  { to: '/performance', label: 'Performance', icon: Speedometer },
  { to: '/tasks', label: 'Tasks', icon: Flask },
  { to: '/benchmarks', label: 'Benchmarks', icon: Book },
]
// Naive UI theme fonts: v-sans (Fira Sans) globally, v-mono (Fira Code) for
// monospace slots. Self-hosted webfonts loaded in main.ts via vfonts.
const themeOverrides = {
  common: {
    fontFamily: 'v-sans, Inter, -apple-system, "Segoe UI", sans-serif',
    fontFamilyMono: 'v-mono, ui-monospace, Consolas, monospace',
  },
}
onMounted(async () => { try { const config = await api<ConfigResponse>('/api/v1/config'); if (config.outputs_root && rootPath.value === './outputs') rootPath.value = config.outputs_root } catch { /* The pages expose API errors with retry controls. */ } })
</script>
<template>
  <n-config-provider :theme="dark ? darkTheme : null" :theme-overrides="themeOverrides">
    <n-global-style />
    <n-message-provider><n-dialog-provider>
        <n-layout position="absolute" class="app-shell" :class="{ dark }">
          <n-layout-header position="absolute" bordered class="app-header">
            <n-flex align="center" :size="18" :wrap="false" class="header-left">
              <router-link class="brand" to="/performance"><span class="brand-icon">V</span> VEval</router-link>
              <n-divider vertical class="brand-divider" />
              <n-flex align="center" :size="4" :wrap="false">
                <n-button v-for="item in navItems" :key="item.to" round :quaternary="route.path !== item.to"
                  :secondary="route.path === item.to" :type="route.path === item.to ? 'info' : 'default'"
                  @click="router.push(item.to)">
                  <template #icon>
                    <n-icon :component="item.icon" />
                  </template>
                  {{ item.label }}
                </n-button>
              </n-flex>
            </n-flex>
            <n-button quaternary size="small" @click="toggleTheme"
              :aria-label="dark ? 'Switch to light theme' : 'Switch to dark theme'">
              <template #icon>
                <n-icon :component="dark ? Sunny : Moon" />
              </template>
              {{ dark ? 'Light' : 'Dark' }}
            </n-button>
          </n-layout-header>
          <main class="app-body">
            <div class="page-container"><router-view /></div>
            <footer class="app-footer">VEval · Local performance analysis <span>Vue 3 / Naive UI</span></footer>
          </main>
        </n-layout>
      </n-dialog-provider></n-message-provider>
  </n-config-provider>
</template>
