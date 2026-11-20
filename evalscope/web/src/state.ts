import { ref } from 'vue'
export const dark = ref(localStorage.getItem('evalscope-theme') === 'dark')
export const rootPath = ref('./outputs')
export function toggleTheme() {
  dark.value = !dark.value
  localStorage.setItem('evalscope-theme', dark.value ? 'dark' : 'light')
}
