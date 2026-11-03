/**
 * 跟随 MoviePilot 宿主主题的响应式状态。
 *
 * 宿主会把当前配色与材质投影到根节点属性上（`app/utils/themePalette.ts`）：
 * - `data-glass-color-scheme`：`light` | `dark`（明暗，auto 偏好下随系统实时更新）
 * - `data-theme`：`glass` | `plain`（是否启用玻璃材质）
 * - `data-theme-preference`：`auto` | `light` | `dark`
 *
 * 因此插件只需要监听属性变化并通过 CSS 变量/类名响应，无需刷新页面。对不提供这些
 * 属性的旧宿主或独立开发环境，回退到 Vuetify 根类与 `prefers-color-scheme`。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'

const DARK_QUERY = '(prefers-color-scheme: dark)'
const OBSERVED_ATTRIBUTES = [
  'class',
  'data-theme',
  'data-theme-preference',
  'data-glass-color-scheme',
  'data-glass-appearance',
  'data-glass-ui-style',
  'data-glass-quality',
]
const THEME_CHANGE_EVENT = 'moviepilot-theme-customizer-change'

/** 读取元素 data-* 属性上声明的配色。 */
function readSchemeFromAttributes(element) {
  const dataset = element?.dataset || {}
  if (dataset.glassColorScheme === 'dark' || dataset.glassColorScheme === 'light') {
    return dataset.glassColorScheme
  }
  if (dataset.theme === 'dark' || dataset.theme === 'light') {
    return dataset.theme
  }
  return ''
}

/** 读取 Vuetify 根类上声明的配色。 */
function readSchemeFromClass(element) {
  const className = element?.className
  if (typeof className !== 'string') return ''
  if (className.includes('v-theme--dark')) return 'dark'
  if (className.includes('v-theme--light')) return 'light'
  return ''
}

/** 解析宿主当前的明暗配色与玻璃材质状态。 */
export function resolveHostTheme() {
  const html = document.documentElement
  const body = document.body
  const application = document.querySelector('.v-application')

  let scheme =
    readSchemeFromAttributes(html) ||
    readSchemeFromAttributes(body) ||
    readSchemeFromClass(application) ||
    readSchemeFromClass(html) ||
    readSchemeFromClass(body)
  if (!scheme) {
    const media = window.matchMedia?.(DARK_QUERY)
    scheme = media?.matches ? 'dark' : 'light'
  }

  const themeName = html?.dataset?.theme || body?.dataset?.theme || ''
  const applicationGlass =
    typeof application?.className === 'string' && application.className.includes('v-theme--glass')
  return {
    scheme,
    isDark: scheme === 'dark',
    isGlass: themeName === 'glass' || (!themeName && applicationGlass),
  }
}

/** 提供实时跟随宿主主题的响应式状态。 */
export function useHostTheme() {
  const initial = resolveHostTheme()
  const isDark = ref(initial.isDark)
  const isGlass = ref(initial.isGlass)
  let observer = null
  let mediaQuery = null

  /** 重新解析宿主属性；仅在值变化时写响应式状态，避免无意义渲染。 */
  function refresh() {
    const next = resolveHostTheme()
    if (isDark.value !== next.isDark) isDark.value = next.isDark
    if (isGlass.value !== next.isGlass) isGlass.value = next.isGlass
  }

  /** 连接属性监听；宿主布局可能异步创建 .v-application，因此每次重连都重新收集。 */
  function observe() {
    if (typeof MutationObserver === 'undefined') return
    const targets = [
      document.documentElement,
      document.body,
      document.querySelector('.v-application'),
    ].filter(Boolean)
    observer?.disconnect()
    observer = new MutationObserver(refresh)
    for (const target of targets) {
      observer.observe(target, { attributes: true, attributeFilter: OBSERVED_ATTRIBUTES })
    }
  }

  onMounted(() => {
    refresh()
    observe()
    mediaQuery = window.matchMedia?.(DARK_QUERY) ?? null
    mediaQuery?.addEventListener?.('change', refresh)
    window.addEventListener(THEME_CHANGE_EVENT, refresh)
  })

  onUnmounted(() => {
    observer?.disconnect()
    observer = null
    mediaQuery?.removeEventListener?.('change', refresh)
    window.removeEventListener(THEME_CHANGE_EVENT, refresh)
  })

  return {
    isDark,
    isGlass,
    isLight: computed(() => !isDark.value),
    refresh,
  }
}
