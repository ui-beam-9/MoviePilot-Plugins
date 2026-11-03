#  OidcAuth 更新日志

## v0.3.7

### 新增

- **主题实时跟随系统/宿主**：OIDC 认证全页组件改为读取宿主根节点投影的 `data-glass-color-scheme` / `data-theme` / `data-theme-preference`，并通过 MutationObserver + `prefers-color-scheme` 监听实时响应；系统或宿主切换浅色/深色时页面立即切换，无需刷新。深色下保持原有主题。
- **文字与图标同步切换**：标题、描述、步骤、标签、按钮、状态提示等文字颜色在浅色下统一为黑色、深色下统一为白色（填充彩色按钮/序号圆点上的文字仍为白色以保证对比度）；并额外提供一层不依赖 JS 类名的宿主属性 / 系统配色兜底样式，避免主题切换瞬间或判定延迟导致文字仍是旧配色。
- **玻璃材质适配**：宿主启用玻璃效果（`data-theme=glass`）时，页面背景透明以透出宿主壁纸光学层，卡片、步骤、特性标签等使用宿主投影的 `--glass-*` 变量实现毛玻璃；账号图标等品牌元素保持原样式，不做玻璃化；关闭玻璃时保持原有实色主题。

### 修复

- **绑定失败显示真实原因**：绑定页在 `postMessage` 丢失时改为读取回调页写入的 `BroadcastChannel` / `localStorage` 载荷，并新增 `nonce` 轮询 `/bind-result` 兜底；「该 OIDC 账号已绑定其他用户」「绑定用户不存在或已禁用」「state 过期」等真实错误会直接展示，不再一律提示「窗口已关闭，请重试」。
- **浅色主题修正**：原实现只识别 Vuetify 根类与 `data-theme` 的 `light/dark`，而宿主玻璃主题下该属性为 `glass/plain`，导致浅色从未生效；现统一从宿主配色属性解析，并补充浅色+玻璃组合样式。

---

## v0.3.6

> **来源**：
> - GitHub Issue [#2](https://github.com/ui-beam-9/MoviePilot-Plugins/issues/2) — MoviePilot 3.0.0 下 OIDC 登录/绑定失败，回调抛 `'NoneType' object has no attribute 'execute'`，登录页弹 `[object Object]`。
> - GitHub Issue [#3](https://github.com/ui-beam-9/MoviePilot-Plugins/issues/3) — 建议同步官方 V3 修复并发布更高版本，解除插件市场按最高版本合并导致的更新锁死。
> - 上游根因与修复参考：[jxxghp/MoviePilot-Plugins#1207](https://github.com/jxxghp/MoviePilot-Plugins/issues/1207)。

### 修复

- **MoviePilot V3 下登录/绑定回调崩溃**：V3 将宿主数据库模型改为显式 Session 原语，`User.get(db=None, ...)` / `User.get_by_name(db=None, ...)` 会抛 `'NoneType' object has no attribute 'execute'`。登录回调、绑定回调、按用户名自动绑定 3 处已改用 V2/V3 均保留的 `UserOper` 兼容访问层（V3 走 `get_by_id`，V2 走 `list()` 兜底），修复 V3 下无法绑定与 OIDC 登录失败（issue #2、上游 jxxghp/MoviePilot-Plugins#1207）。
- **MoviePilot V2.15.2+ 插件无法加载**：宿主认证模块由 `app.core.auth_bridge` 改名为 `app.core.auth`，插件改为按 `app.core.auth` → `app.core.auth_bridge` 顺序动态加载认证票据工厂，兼顾旧版 V2、V2.15.2+ 与 V3 兼容层（issue #2）。
- **登录页弹窗关闭后登录无响应**：IdP 的 COOP 等策略会切断 `window.opener`，导致回调页 `postMessage` 丢失。回调页改为 postMessage / BroadcastChannel / localStorage 多通道投递并自动关闭，登录页新增 `nonce` 轮询 `/login-result` 兜底，弹窗关闭后仍能取回票据完成登录。
- **登录页错误提示显示 `[object Object]`**：`AuthPage` 的错误事件改为向宿主传递字符串消息（宿主只识别 `Error` 或字符串），失败时显示可读中文提示。

### 说明

- 保留 v0.3.5 的「使用代理」开关行为，不随官方 v0.3.4 无条件走 `PROXY_HOST` 的写法回退。
- 同步官方 v0.3.4 的 V2/V3 用户查询修复并发布 0.3.6，解除插件市场按最高版本合并导致的更新锁死（issue #3）。

---

## v0.3.5

> **来源**：GitHub Issue [#1](https://github.com/ui-beam-9/MoviePilot-Plugins/issues/1) — 用户 hyuan280 反馈 OIDC 认证默认强制走 MP 代理，导致内网/局域网 IdP 被代理拦截、登录失败，希望「不要默认使用 MP 的代理，使用外网 Provider 的按需开启」。

### 优化

- **OIDC 请求默认直连、不再强制走 MP 代理**：新增「使用代理」开关（配置项 `use_proxy`，默认关闭）。关闭时 3 处 OIDC 网络请求（发现文档 / 换取 Token / 拉取用户信息）直接连接 Provider，解决内网/局域网 IdP 被 MP 全局代理拦截导致登录失败的问题；仅当 Provider 位于外网、必须科学上网才能访问时，才在插件配置中开启此开关。
- **配套前端开关**：`ConfigPage.vue` 新增「使用代理」切换项，默认关闭。

---

## v0.3.4

### 优化

- **回调地址样式优化**：ConfigPage 回调地址展示区域视觉优化，提升可读性与复制体验

---

## v0.3.3

### 概述

v0.3.2 因网页源码错误导致前端 UI 回退至 v0.2.0，且网页源码（CSS / JS / HTML / SVG / 图标脚本）被误删。v0.3.3 通过反推 v0.3.0 的编译产物，将网页源码重新写出，恢复 v0.3.0 重构后的完整 UI，同时保留 v0.3.1 和 v0.3.2 的全部修复。

### 前端 `AppPage.vue`

- **恢复双栏布局重构**：左侧特性介绍 + 右侧绑定状态
- **恢复动态背景装饰**：渐变光斑、浮动光点动画
- **恢复三步绑定可视化**：跳转 IdP → 完成认证 → 自动绑定，四种状态 + 动态图标
- **恢复深色/浅色主题自适应**
- **恢复 postMessage 通信增强**：弹窗绑定事件驱动 + 1s 轮询兜底
- **恢复已绑定详情卡片**：用户信息、Subject 脱敏截断、有效标识
- **恢复解绑确认流程**：两步确认防误操作
- **恢复功能开关感知**：OIDC 关闭时黄色警告条 + 按钮 disabled
- **恢复四个特性介绍卡片**：单点登录、免密认证、统一账号、安全可靠
- **恢复底部信息栏**：版权提示 + 版本号展示

### 网页源码

- 从 v0.3.0 编译产物反推恢复全部网页原型源码
- 恢复网页源码上传至仓库

---

## v0.3.2

### 全栈

- 插件配置属性增加中文注释，提升可维护性
- `plugin_icon` 改为指向官方插件库图标文件，确保图标正确加载
- 插件加载顺序调整为最小值 1，确保优先加载

### 前端 `ConfigPage.vue`

- **回调地址复制增强**：支持按钮一键复制和文本选择复制两种方式
- **修复非 HTTPS 环境下复制失败**：增加 `document.execCommand('copy')` 回退方案，兼容 HTTP 环境

---

## v0.3.1

### 后端 `__init__.py`（Code Review 修复）

- 修复回调事件类型不匹配：绑定流程错误时 `event_type` 动态设为 `oidcauth_bind_callback`，避免前端仅显示通用提示
- 移除解绑方法中多余的 `_ensure_login_ready()` 检查，允许 OIDC 关闭状态下正常解绑

---

## v0.3.0

### 前端 `AppPage.vue`（完全重构）

- **双栏布局重构**：废弃旧版单页卡片，改为左侧特性介绍 + 右侧绑定状态的现代化双栏布局
- **动态背景装饰**：渐变光斑、浮动光点动画组成的沉浸式背景层
- **三步绑定可视化**：绑定流程拆分为 3 步（跳转 IdP → 完成认证 → 自动绑定），每步支持 pending / loading / done / error 四种状态 + 动态图标
- **深色/浅色主题自适应**：`MutationObserver` 监听 Vuetify 主题变化，自动切换完整深/浅配色方案
- **postMessage 通信增强**：弹窗绑定改用 `postMessage` 事件驱动 + 1s 轮询兜底，替换旧版纯轮询方式
- **已绑定详情卡片**：展示绑定用户、OIDC Subject（脱敏截断）、认证状态（绿色"有效"标识）+ 用户名备注
- **解绑确认流程**：新增两步确认（点击解绑 → 确认/取消），防止误操作
- **功能开关感知**：OIDC 关闭时显式展示黄色警告条 + 绑定/解绑按钮自动 disabled
- **四个特性介绍卡片**：左侧新增单点登录、免密认证、统一账号、安全可靠四张彩色特性卡片
- **底部信息栏**：版权提示 + 插件版本号展示

### 后端 `__init__.py`

- 图标由 `Authelia_A.png` 改为 `Oidcauth_A.png`
- 版本号 `0.2.0` → `0.3.0`

---

## v0.2.0

### 后端 `__init__.py`

- **修复 PROXY_HOST 为空时崩溃**：所有 `proxy=settings.PROXY_HOST` 改为 `proxy=settings.PROXY_HOST or None`（3 处）
- **回调 HTML 美化**：从极简白屏升级为带关闭按钮 ✕、居中排版、200ms 延迟自动关闭的友好页面
- **补充配置表单使用指南**：`status()` 接口新增 `redirect_uri`、`masked_sub` 等字段

### 前端 `AuthPage.vue`

- **挂载后自动跳转 OIDC 授权**：`onMounted` 自动调用 `checkAndStart()`，免去手动点击按钮
- **加载动画**：新增 `checking` 状态 + `VProgressCircular` 旋转指示器
- **错误重试机制**：错误时展示"重试"按钮，点击可重新发起认证
- **增强错误信息**：新增"管理员未启用 OIDC 认证"、"无法连接到认证服务"等精确提示
- **`messageReceived` 防误判**：弹窗关闭时检查是否已收到 postMessage，避免误报"认证窗口已关闭"

---

## v0.1.0

### 首次发布

- **OIDC 授权码流程登录**：支持标准 OIDC Authorization Code Flow
- **账号绑定/解绑**：已登录用户可绑定 OIDC 身份，支持解绑
- **Provider 配置**：支持任意兼容标准 OIDC 协议的服务（Authelia、Keycloak、Casdoor 等）
- **联邦认证界面**：基于 Vue 3 + Vite Federation 的前端组件
- **登录票据认证桥接**：`create_plugin_auth_ticket` 与 MoviePilot 认证系统集成
- **图标**：`plugin_icon` 为 `Authelia_A.png`
- **作者信息**：`plugin_author` 为 `ui-beam-9,jxxghp`
