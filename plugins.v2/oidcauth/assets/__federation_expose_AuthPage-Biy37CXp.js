import { importShared } from './__federation_fn_import-JrT3xvdd.js';

const {resolveComponent:_resolveComponent,openBlock:_openBlock,createBlock:_createBlock,createCommentVNode:_createCommentVNode,createElementBlock:_createElementBlock,toDisplayString:_toDisplayString,createTextVNode:_createTextVNode,withCtx:_withCtx} = await importShared('vue');


const _hoisted_1 = { class: "oidc-auth-page text-center" };
const _hoisted_2 = {
  key: "checking-text",
  class: "text-body-2 text-medium-emphasis mb-2"
};
const _hoisted_3 = {
  key: "loading-text",
  class: "text-body-2 text-medium-emphasis mb-2"
};

const {computed,onMounted,onUnmounted,ref} = await importShared('vue');


const CALLBACK_CHANNEL_NAME = 'moviepilot-oidcauth';
const CALLBACK_STORAGE_KEY = 'moviepilot-oidcauth:last-payload';
const RESULT_POLL_INTERVAL_MS = 1000;
const POPUP_CLOSED_GRACE_TICKS = 8;


const _sfc_main = {
  __name: 'AuthPage',
  props: {
  api: { type: Object, default: () => ({}) },
  provider: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: 'OidcAuth' },
},
  emits: ['authenticated', 'error', 'close'],
  setup(__props, { emit: __emit }) {

const props = __props;

const emit = __emit;

// 回调结果的多通道约定：postMessage / BroadcastChannel / localStorage / 服务端轮询
const checking = ref(true);
const loading = ref(false);
const errorMessage = ref('');
let pollTimer = null;
let messageChannel = null;
let popupWindow = null;
let messageReceived = false;
let callbackNonce = '';
let popupClosedTicks = 0;

const pluginBase = computed(() => `plugin/${props.pluginId || 'OidcAuth'}`);
const providerName = computed(() => props.provider?.name || 'OIDC 登录');

/** 拼接 API 路径为可用于 window.open 的 URL。 */
function buildApiUrl(path) {
  const base = props.api?.defaults?.baseURL || '/api/v1/';
  const normalizedBase = base.endsWith('/') ? base : `${base}/`;
  const normalizedPath = String(path || '').replace(/^\/+/, '');
  return `${normalizedBase}${normalizedPath}`
}

/** 解包插件接口的 { success, message, data } 响应，兼容裸数据返回。 */
function unwrap(response) {
  if (response && Object.prototype.hasOwnProperty.call(response, 'data')) {
    return response.data
  }
  return response
}

/** 生成登录回调结果的一次性标识（服务端按此缓存结果供轮询）。 */
function createNonce() {
  if (typeof window.crypto?.randomUUID === 'function') {
    return window.crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/** 清理结果轮询定时器。 */
function clearPollTimer() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
}

/** 注销全部回调监听通道。 */
function stopListening() {
  window.removeEventListener('message', handleOidcMessage);
  window.removeEventListener('storage', handleStorageMessage);
  if (messageChannel) {
    try {
      messageChannel.close();
    } catch (_) {
      // 忽略关闭异常
    }
    messageChannel = null;
  }
}

/** 标记登录结果已处理并停止等待。 */
function settle() {
  messageReceived = true;
  loading.value = false;
  clearPollTimer();
  stopListening();
  try {
    popupWindow?.close();
  } catch (_) {
    // 忽略跨域关闭错误
  }
  popupWindow = null;
}

/** 处理一次回调载荷（postMessage / 广播 / localStorage / 轮询共用入口）。 */
function handlePayload(payload) {
  if (messageReceived) return false
  if (!payload || payload.type !== 'oidcauth_callback') return false
  const nonce = payload.data?.nonce;
  if (callbackNonce && nonce && nonce !== callbackNonce) return false
  settle();
  if (payload.success && payload.data?.ticket) {
    emit('authenticated', { ticket: payload.data.ticket });
    return true
  }
  errorMessage.value = payload.message || 'OIDC 认证失败';
  emit('error', errorMessage.value);
  return true
}

/** window.message 通道；IdP 的 COOP 策略可能切断 opener，故仅作快速路径。 */
function handleOidcMessage(event) {
  if (event.origin !== window.location.origin) return
  handlePayload(event.data);
}

/** localStorage storage 事件通道：跨标签页可用，不依赖 opener。 */
function handleStorageMessage(event) {
  if (event.key !== CALLBACK_STORAGE_KEY || !event.newValue) return
  try {
    handlePayload(JSON.parse(event.newValue));
  } catch (_) {
    // 忽略脏数据
  }
}

/** 读取回调页写入 localStorage 的兜底载荷。 */
function readStoredPayload() {
  try {
    const raw = window.localStorage.getItem(CALLBACK_STORAGE_KEY);
    if (!raw) return false
    const handled = handlePayload(JSON.parse(raw));
    window.localStorage.removeItem(CALLBACK_STORAGE_KEY);
    return handled
  } catch (_) {
    return false
  }
}

/** 轮询服务端登录结果，覆盖 postMessage 全部丢失的场景。 */
async function pollLoginResult() {
  try {
    const response = await props.api.get(
      `${pluginBase.value}/login-result?nonce=${encodeURIComponent(callbackNonce)}`,
    );
    const result = unwrap(response);
    if (result?.status !== 'done') return false
    return handlePayload({
      type: 'oidcauth_callback',
      success: result.success,
      error: result.error,
      message: result.message,
      data: result.data,
    })
  } catch (_) {
    return false
  }
}

/** 启动结果轮询；弹窗关闭后仍保留若干次重试。 */
function startResultPolling() {
  pollTimer = setInterval(async () => {
    if (messageReceived) return
    if (await pollLoginResult()) return
    if (readStoredPayload()) return
    if (popupWindow?.closed) popupClosedTicks += 1;
    if (popupClosedTicks >= POPUP_CLOSED_GRACE_TICKS) {
      settle();
      errorMessage.value = '认证窗口已关闭';
      emit('error', errorMessage.value);
    }
  }, RESULT_POLL_INTERVAL_MS);
}

/** 先自检 OIDC 是否已启用，再决定是否发起授权弹窗。 */
async function checkAndStart() {
  checking.value = true;
  errorMessage.value = '';
  try {
    const response = await props.api.get(`${pluginBase.value}/public/status`);
    const data = unwrap(response);
    if (!data?.enabled) {
      errorMessage.value = '管理员未启用OIDC认证，请联系管理员开启';
      emit('error', errorMessage.value);
      return
    }
    startLogin();
  } catch {
    errorMessage.value = '无法连接到认证服务';
    emit('error', errorMessage.value);
  } finally {
    checking.value = false;
  }
}

/** 发起 OIDC 登录授权弹窗，并建立多通道结果监听。 */
function startLogin() {
  errorMessage.value = '';
  loading.value = true;
  messageReceived = false;
  popupClosedTicks = 0;
  callbackNonce = createNonce();
  window.addEventListener('message', handleOidcMessage);
  window.addEventListener('storage', handleStorageMessage);
  try {
    messageChannel =
      typeof BroadcastChannel === 'function'
        ? new BroadcastChannel(CALLBACK_CHANNEL_NAME)
        : null;
    if (messageChannel) {
      messageChannel.onmessage = event => handlePayload(event.data);
    }
  } catch (_) {
    messageChannel = null;
  }
  const popup = window.open(
    buildApiUrl(
      `${pluginBase.value}/authorize?nonce=${encodeURIComponent(callbackNonce)}`,
    ),
    'moviepilot_oidc_login',
    'width=600,height=720,left=200,top=80',
  );
  if (!popup) {
    stopListening();
    loading.value = false;
    errorMessage.value = '浏览器阻止了认证弹窗';
    emit('error', errorMessage.value);
    return
  }
  popupWindow = popup;
  startResultPolling();
}

/** 组件挂载后自检，通过后自动发起登录。 */
onMounted(() => {
  checkAndStart();
});

/** 组件卸载时清理监听器和定时器。 */
onUnmounted(() => {
  clearPollTimer();
  stopListening();
});

return (_ctx, _cache) => {
  const _component_VProgressCircular = _resolveComponent("VProgressCircular");
  const _component_VAlert = _resolveComponent("VAlert");
  const _component_VBtn = _resolveComponent("VBtn");

  return (_openBlock(), _createElementBlock("div", _hoisted_1, [
    (checking.value)
      ? (_openBlock(), _createBlock(_component_VProgressCircular, {
          key: "checking",
          indeterminate: "",
          color: "primary",
          class: "mb-4"
        }))
      : _createCommentVNode("", true),
    (checking.value)
      ? (_openBlock(), _createElementBlock("div", _hoisted_2, "正在检查认证服务状态..."))
      : _createCommentVNode("", true),
    (!checking.value && loading.value)
      ? (_openBlock(), _createBlock(_component_VProgressCircular, {
          key: "loading",
          indeterminate: "",
          color: "primary",
          class: "mb-4"
        }))
      : _createCommentVNode("", true),
    (!checking.value && loading.value)
      ? (_openBlock(), _createElementBlock("div", _hoisted_3, "正在打开 " + _toDisplayString(providerName.value) + " 授权页面...", 1))
      : _createCommentVNode("", true),
    (!loading.value && !checking.value && errorMessage.value)
      ? (_openBlock(), _createBlock(_component_VAlert, {
          key: 4,
          type: "error",
          variant: "tonal",
          class: "mb-2"
        }, {
          default: _withCtx(() => [
            _createTextVNode(_toDisplayString(errorMessage.value), 1)
          ]),
          _: 1
        }))
      : _createCommentVNode("", true),
    (!loading.value && !checking.value)
      ? (_openBlock(), _createBlock(_component_VBtn, {
          key: 5,
          block: "",
          color: "primary",
          onClick: checkAndStart
        }, {
          default: _withCtx(() => [...(_cache[1] || (_cache[1] = [
            _createTextVNode("重试", -1)
          ]))]),
          _: 1
        }))
      : _createCommentVNode("", true),
    (!loading.value && !checking.value)
      ? (_openBlock(), _createBlock(_component_VBtn, {
          key: 6,
          block: "",
          variant: "text",
          class: "mt-2",
          onClick: _cache[0] || (_cache[0] = $event => (emit('close')))
        }, {
          default: _withCtx(() => [...(_cache[2] || (_cache[2] = [
            _createTextVNode("取消", -1)
          ]))]),
          _: 1
        }))
      : _createCommentVNode("", true)
  ]))
}
}

};

export { _sfc_main as default };
