import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import vueJsx from '@vitejs/plugin-vue-jsx'
import { localizeVditor } from './vite-plugins/localize-vditor'

export default defineConfig({
  plugins: [vue(), vueJsx(), localizeVditor()],
  server: {
    host: '127.0.0.1',
    port: 9001,
    proxy: { '/api': 'http://127.0.0.1:9000', '/health': 'http://127.0.0.1:9000' },
  },
  build: { chunkSizeWarningLimit: 6000 },
})
