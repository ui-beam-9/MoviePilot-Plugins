# OIDC 认证 - OidcAuth

通过 OpenID Connect Provider 为 MoviePilot 提供插件化登录与账号绑定。

源自 [MoviePilot PR #5882](https://github.com/jxxghp/MoviePilot/pull/5882)，后经仓库维护者建议以插件形式实现。

## 兼容性

- MoviePilot V2 / V3 共用同一份实现：宿主用户查询走 V2/V3 均保留的 `UserOper` 兼容访问层，认证票据工厂按 `app.core.auth` → `app.core.auth_bridge` 顺序动态加载。
- V3 直接使用本插件的 `plugins.v2` 条目，无需 `plugins.v3` 专用副本。

## 支持的 OIDC Provider

- Authelia
- Keycloak
- Casdoor
- 其他兼容标准 OIDC 协议的服务

## 模块结构

```
oidcauth/
├── __init__.py         # 插件主类：生命周期、配置表单、认证端点、事件处理
├── index.html          # 前端入口 HTML
├── index.dev.html      # 前端开发环境 HTML
├── vite.config.js      # Vite 构建配置（模块联邦）
├── package.json        # 前端依赖配置
├── src/                # 前端源码（Vue 3 + Vite + Vuetify）
│   ├── main.js         # 前端入口
│   ├── composables/    # 组合式函数（如 useHostTheme 跟随宿主主题）
│   └── components/     # Vue 组件
│       ├── AuthPage.vue    # OIDC 授权登录页
│       ├── AppPage.vue     # 绑定管理页（双栏布局）
│       ├── ConfigPage.vue  # 插件配置页
│       └── Page.vue        # 详情页
├── assets/             # 编译后的前端资源（模块联邦 remoteEntry）
└── CHANGELOG.md        # 版本更新日志
```

---

## 配置指南

### 前置条件

- 已有可用的 OIDC Provider（如 Authelia、Keycloak、Casdoor）
- MoviePilot 服务已部署并可正常访问

### 第一步：配置 OIDC Provider

以 Authelia 为例：

1. 在 Authelia 配置中添加 MoviePilot 作为客户端：

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: movipilot
        client_name: MoviePilot
        client_secret: your-client-secret
        redirect_uris:
          - https://your-movipilot-domain/api/v1/plugin/OidcAuth/callback
        scopes:
          - openid
          - profile
          - email
```

2. 记录 `client_id`、`client_secret` 与 Issuer URL

### 第二步：在 MoviePilot 中配置插件

进入 MoviePilot → 设置 → 插件 → OidcAuth：

| 字段 | 填写内容 |
|------|----------|
| **OIDC Issuer URL** | OIDC Provider 的 Issuer URL（如 `https://auth.example.com`） |
| **Client ID** | 第一步配置的 `client_id` |
| **Client Secret** | 第一步配置的 `client_secret` |
| **Scopes** | 留空使用默认值 `openid profile email` |
| **回调地址覆盖（选填）** | 默认使用 `/api/v1/plugin/OidcAuth/callback`，反向代理或自定义域名时可显式指定 |
| **用户名 Claim** | 默认 `preferred_username`，用于自动绑定匹配 |
| **邮箱 Claim** | 默认 `email` |
| **允许自动绑定用户名** | 开启后，OIDC 身份的用户名与本地用户相同时自动绑定 |
| **使用代理** | 默认关闭（直连 Provider）；Provider 在公网且必须经 MoviePilot 全局代理访问时才开启 |

保存设置后，状态应显示为「已启用」。

### 第三步：测试连接

1. 在插件页面点击 **「测试连接」** 按钮
2. 应显示「连接成功」及 Provider 基本信息
3. 如果失败，检查 Issuer URL 与 Client 配置是否正确

### 第四步：使用 OIDC 登录

1. 退出 MoviePilot 登录
2. 在登录页应看到 OIDC 登录按钮（名称取「登录入口名称」配置）
3. 点击后跳转到 OIDC Provider 授权页面
4. 完成授权后弹窗自动关闭并完成登录

### 绑定 / 解绑已有账号

1. 登录 MoviePilot
2. 点击左侧菜单 **「系统」→「OIDC 认证」**
3. 点击 **「绑定 OIDC 账号」**，跳转 Provider 完成授权后自动关联
4. 以后可直接用 OIDC 登录；需要取消关联时在同一页面点击「解绑 OIDC 账号」

---

## 主题与外观

- 插件页面跟随 MoviePilot 的主题设置实时切换，无需刷新：
  - 宿主主题设为「跟随系统」时，系统切浅色/深色，页面立即切换；
  - 浅色模式文字为黑色，深色模式文字为白色（彩色按钮、步骤序号等填充背景上的文字保持白色）；
  - 宿主开启玻璃效果时，页面透出壁纸并使用毛玻璃卡片；关闭后恢复实色主题；账号图标等品牌元素不参与玻璃化。
- 主题由宿主的 `data-glass-color-scheme`、`data-theme`、`data-theme-preference` 属性驱动，并带有 `prefers-color-scheme` 兜底。

---

## 常见问题

### 1. 登录页没有显示 OIDC 登录按钮？

- 确认插件已启用，且 Issuer URL、Client ID、Client Secret 配置完整并保存成功；
- 保存后刷新登录页；若仍不显示，先在插件页面点击「测试连接」确认 Provider 可访问。

### 2. 回调报错 `redirect_uri_mismatch`？

- OIDC Provider 中登记的 `redirect_uris` 必须与 MoviePilot 实际使用的回调地址完全一致（协议、端口、路径、结尾斜杠）；
- 默认回调地址：`https://your-movipilot-domain/api/v1/plugin/OidcAuth/callback`；
- 使用反向代理、子路径或自定义域名时，在插件配置中显式填写「回调地址覆盖」，并同步到 Provider。

### 3. 绑定成功了，但用 OIDC 登录提示「该 OIDC 账号尚未绑定 MoviePilot 用户」？

- 绑定以 `issuer + sub` 为键：修改过 Issuer URL 会导致旧绑定无法匹配，需要重新绑定；
- 确认登录时使用的是绑定时的同一个 Provider 账号；
- 确认绑定操作是在目标本地账号下完成的。

### 4. 开启了「允许自动绑定用户名」但不生效？

- 自动绑定依赖用户名 Claim（默认 `preferred_username`）与本地用户名完全一致；
- 检查 IdP 返回的用户名是否为空、是否带前后空格或大小写差异，必要时在插件配置中改用其他 Claim。

### 5. 内网 / 局域网 IdP 登录超时或连接失败？

- 插件默认直连 Provider，不使用 MoviePilot 全局代理，内网 Provider 请保持「使用代理」关闭；
- 仅当 Provider 位于公网、必须经代理访问时才开启「使用代理」。

### 6. 提示「当前用户已绑定 OIDC 账号」或「该 OIDC 账号已绑定其他用户」？

- 一个本地用户只能绑定一个 OIDC 身份，一个 OIDC 身份也只能绑定一个本地用户；
- 先在插件页面解绑，再重新绑定。

### 7. 如何更换绑定的 OIDC 账号？

1. 登录 MoviePilot，进入「系统 → OIDC 认证」；
2. 点击「解绑 OIDC 账号」；
3. 再点击「绑定 OIDC 账号」，使用新的 OIDC 身份完成授权。

### 8. 多 worker / 多实例部署时 OIDC 登录偶发失败？

- 登录票据为进程内单次有效（默认 120 秒）；
- 多 worker 部署时请确保回调请求与票据兑换请求落在同一进程，或使用单 worker 部署。

### 9. 插件页面主题没有跟随系统变化？

- 宿主主题需设为「跟随系统」，页面才会随操作系统明暗变化；若手动锁定了深色/浅色，页面跟随宿主设置；
- 玻璃效果跟随 MoviePilot 的玻璃材质开关（浏览器无法读取操作系统级透明效果开关）；
- 升级或替换前端资源后请强刷页面（`Ctrl+Shift+R`），避免浏览器继续使用旧缓存。

---

## API 端点

插件路由统一挂载在 `/api/v1/plugin/OidcAuth/` 下；普通 JSON 接口返回 `{ success, message, data }` envelope。

| 方法 | 路径 | 鉴权 | 说明 |
|------|------|------|------|
| `GET` | `/public/status` | 匿名 | 登录页公开状态（是否启用、显示名称、图标） |
| `GET` | `/authorize` | 匿名 | 发起 OIDC 登录授权跳转；可选查询参数 `nonce`（登录页用于结果轮询兜底） |
| `GET` | `/callback` | 匿名 | OIDC 回调（`code` / `state` / `error` / `error_description`），返回 HTML 并通过多通道通知发起页 |
| `GET` | `/login-result` | 匿名 | 按 `nonce` 查询登录回调结果：`{"status":"pending"}` 或 `{"status":"done", ...}` |
| `GET` | `/bind-result` | 匿名 | 按 `nonce` 查询绑定回调结果（成功或真实失败原因），供绑定页在消息丢失时兜底 |
| `GET` | `/status` | Bearer | 当前用户的绑定状态；管理员额外返回插件配置 |
| `POST` | `/config` | Bearer（管理员） | 保存插件配置 |
| `POST` | `/test` | Bearer（管理员） | 测试 OIDC Provider 发现文档与端点 |
| `POST` | `/bind/start` | Bearer | 发起账号绑定，返回 `{"authorize_url": "..."}` |
| `POST` | `/unbind` | Bearer | 解绑当前用户的 OIDC 账号 |

> 说明：`/authorize`、`/callback` 为浏览器跳转端点；`/login-result`、`/bind-result` 仅用于发起页在回调消息丢失时轮询取结果，nonce 由前端随机生成，结果带 TTL 缓存。

---

## 相关链接

- 问题反馈：[Issues](https://github.com/ui-beam-9/MoviePilot-Plugins/issues)
- 更新日志：[CHANGELOG.md](./CHANGELOG.md)
