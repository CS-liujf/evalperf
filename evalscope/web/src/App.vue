<script lang="ts" setup>
import { Book, DocumentText, Flask, Moon, Speedometer, Sunny } from '@vicons/ionicons-v5'
import {
  darkTheme,
  lightTheme,
  NButton,
  NConfigProvider,
  NDialogProvider,
  NDivider,
  NFlex,
  NGlobalStyle,
  NIcon,
  NLayout,
  NLayoutHeader,
  NMessageProvider,
  NNotificationProvider,
} from 'naive-ui'
import type { Component } from 'vue'
import { watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { dark, toggleTheme } from './state'

const route = useRoute()
const router = useRouter()
// Same five sections as the original dashboard; only Performance is implemented so far.
const navItems: Array<{ to: string; label: string; icon: Component; disabled?: boolean }> = [
  { to: '/reports', label: 'Evaluations', icon: DocumentText, disabled: true },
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
// Naive UI scopes its CSS variables to each component's own root, so plain CSS
// (e.g. styles for content rendered by a third party, like markdown code
// blocks) cannot reach them. Re-export the scrollbar tokens from the active
// theme as custom properties on <html>: the values still come from Naive UI
// (nothing is copied by hand) and follow light/dark switches automatically.
// They go on the document element rather than on a component, because modal
// content is teleported to <body> and would not inherit from a nested element.
watchEffect(() => {
  const theme = (dark.value ? darkTheme : lightTheme).common
  // Keys are typed against the theme's own token names, so a renamed token in
  // a future naive-ui version fails type-checking here instead of silently
  // resolving to `undefined`.
  type Common = typeof theme
  const overrides = themeOverrides.common as Partial<Record<keyof Common, unknown>>
  const tokens: Array<[keyof Common, string]> = [
    ['scrollbarColor', '--n-scrollbar-color'],
    ['scrollbarColorHover', '--n-scrollbar-color-hover'],
    ['scrollbarWidth', '--n-scrollbar-size'],
    ['scrollbarHeight', '--n-scrollbar-size-y'],
    ['scrollbarBorderRadius', '--n-scrollbar-radius'],
  ]
  for (const [token, name] of tokens) {
    document.documentElement.style.setProperty(name, String(overrides[token] ?? theme[token]))
  }
})
</script>
<template>
  <n-config-provider :theme="dark ? darkTheme : null" :theme-overrides="themeOverrides">
    <n-global-style />
    <n-message-provider><n-dialog-provider><n-notification-provider>
        <n-layout position="absolute" class="app-shell" :class="{ dark }">
          <n-layout-header position="absolute" bordered class="app-header">
            <n-flex align="center" :size="18" :wrap="false" class="header-left">
              <router-link class="brand" to="/performance"><img class="brand-icon" src="/favicon.svg" alt="" width="44" height="44" /> EvalPerf</router-link>
              <n-divider vertical class="brand-divider" />
              <n-flex align="center" :size="4" :wrap="false">
                <n-button v-for="item in navItems" :key="item.to" round :quaternary="route.path !== item.to"
                  :secondary="route.path === item.to" :type="route.path === item.to ? 'info' : 'default'"
                  :disabled="item.disabled"
                  @click="!item.disabled && router.push(item.to)">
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
            <footer class="app-footer">EvalPerf · Local evaluation &amp; performance analysis <span>Vue 3 / Naive UI</span></footer>
          </main>
        </n-layout>
      </n-notification-provider></n-dialog-provider></n-message-provider>
  </n-config-provider>
</template>
