// 按需加载的页面：第一次切到它时才去取它的分包。本机静态文件，通常几十毫秒就到——所以加载态延迟
// 120ms 再出现，免得每次切页都闪一下；真取不到（多半是控制台升级后这个页面还开着，旧分包的文件名
// 已经失效）就给出重载入口，不白屏。
import { defineAsyncComponent, type Component } from 'vue'
import PageLoadError from './components/PageLoadError.vue'
import PageLoading from './components/PageLoading.vue'

export const lazyPage = (load: () => Promise<{ default: Component }>) =>
  defineAsyncComponent({
    loader: load,
    delay: 120,
    timeout: 20_000,
    loadingComponent: PageLoading,
    errorComponent: PageLoadError,
  })
