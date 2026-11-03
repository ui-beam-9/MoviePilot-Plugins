import hashlib
import json
import secrets
import threading
import time
from importlib import import_module
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
from fastapi import Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app import schemas
from app.core.config import settings
from app.db.models.user import User
from app.db.user_oper import UserOper, get_current_active_user
from app.log import logger
from app.plugins import _PluginBase


def _load_auth_ticket_factory() -> Callable[..., str]:
    """
    按新旧模块顺序加载 MoviePilot 插件认证票据工厂。

    V2.15.2 起宿主认证模块由 ``app.core.auth_bridge`` 改名为 ``app.core.auth``；
    V3 兼容层同时映射两者。按顺序探测可同时兼容旧版与新版宿主。

    :return: 宿主提供的 ``create_plugin_auth_ticket`` 可调用对象
    :raises ImportError: 两个候选模块都不提供该工厂
    """
    for module_name in ("app.core.auth", "app.core.auth_bridge"):
        try:
            module = import_module(module_name)
        except ModuleNotFoundError as err:
            if err.name != module_name:
                raise
            continue
        factory = getattr(module, "create_plugin_auth_ticket", None)
        if callable(factory):
            return factory
    raise ImportError("MoviePilot 认证模块未提供 create_plugin_auth_ticket")


create_plugin_auth_ticket = _load_auth_ticket_factory()


class OidcAuth(_PluginBase):
    """
    OIDC 认证插件。
    """

    # 插件在界面中的展示名称
    plugin_name = "OIDC 认证"
    # 插件描述
    plugin_desc = (
        "通过 OpenID Connect Provider 为 MoviePilot 提供插件化登录与账号绑定。"
    )
    # 插件图标
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/Oidcauth_A.png"
    # 插件版本，必须和 package.v2.json 中保持一致
    plugin_version = "0.3.7"
    # 作者信息
    plugin_author = "ui-beam-9,jxxghp"
    author_url = "https://github.com/ui-beam-9"
    # 插件标签
    plugin_label = "认证,OIDC,SSO"
    # 插件加载顺序，数值越小越早
    plugin_order = 1

    _STATE_TTL_SECONDS = 300
    _PLUGIN_ID = "OidcAuth"

    def __init__(self):
        """
        初始化插件运行状态。
        """
        super().__init__()
        self._enabled = False
        self._config: Dict[str, Any] = {}
        self._states: Dict[str, Dict[str, Any]] = {}
        self._callback_results: Dict[str, Dict[str, Any]] = {}
        self._state_lock = threading.RLock()

    def init_plugin(self, config: dict = None):
        """
        初始化插件配置。

        :param config: 插件配置
        """
        self._config = self._normalize_config(config or {})
        self._enabled = bool(self._config.get("enabled"))

    def get_state(self) -> bool:
        """
        获取插件启用状态。

        :return: 是否启用
        """
        return bool(self._enabled)

    @staticmethod
    def get_command() -> List[Dict[str, Any]]:
        """
        获取插件命令列表。

        :return: 命令列表
        """
        return []

    def get_api(self) -> List[Dict[str, Any]]:
        """
        注册插件 API。

        :return: API 路由声明列表
        """
        return [
            {
                "path": "/public/status",
                "endpoint": self.public_status,
                "methods": ["GET"],
                "summary": "查询 OIDC 登录公开状态",
                "allow_anonymous": True,
            },
            {
                "path": "/authorize",
                "endpoint": self.authorize,
                "methods": ["GET"],
                "summary": "发起 OIDC 登录",
                "allow_anonymous": True,
            },
            {
                "path": "/callback",
                "endpoint": self.callback,
                "methods": ["GET"],
                "summary": "OIDC 回调",
                "allow_anonymous": True,
            },
            {
                "path": "/login-result",
                "endpoint": self.login_result,
                "methods": ["GET"],
                "summary": "查询 OIDC 登录回调结果",
                "allow_anonymous": True,
            },
            {
                "path": "/bind-result",
                "endpoint": self.bind_result,
                "methods": ["GET"],
                "summary": "查询 OIDC 绑定回调结果",
                "allow_anonymous": True,
            },
            {
                "path": "/status",
                "endpoint": self.status,
                "methods": ["GET"],
                "auth": "bear",
                "summary": "查询 OIDC 插件状态",
            },
            {
                "path": "/config",
                "endpoint": self.save_config_api,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "保存 OIDC 插件配置",
            },
            {
                "path": "/test",
                "endpoint": self.test_api,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "测试 OIDC Provider",
            },
            {
                "path": "/bind/start",
                "endpoint": self.bind_start,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "发起 OIDC 账号绑定",
            },
            {
                "path": "/unbind",
                "endpoint": self.unbind,
                "methods": ["POST"],
                "auth": "bear",
                "summary": "解绑 OIDC 账号",
            },
        ]

    @staticmethod
    def get_render_mode() -> Tuple[str, str]:
        """
        声明插件使用 Vue 联邦组件。

        :return: 渲染模式与构建产物路径
        """
        return "vue", "assets"

    def get_auth_providers(self) -> List[Dict[str, Any]]:
        """
        声明未登录页面可展示的认证入口。

        :return: 认证入口列表
        """
        if not self._is_login_ready():
            return []
        return [
            {
                "id": "oidc",
                "name": self._config.get("provider_name") or "OIDC 登录",
                "icon": "mdi-openid",
                "component": "AuthPage",
                "enabled": True,
            }
        ]

    def get_form(self) -> Tuple[List[dict], Dict[str, Any]]:
        """
        返回 Vue 模式配置表单占位。

        :return: 表单配置与默认模型
        """
        return [], self._config

    def get_page(self) -> List[dict]:
        """
        返回 Vue 模式详情页占位。

        :return: 页面配置
        """
        return []

    def get_sidebar_nav(self) -> List[Dict[str, Any]]:
        """
        声明插件侧栏管理入口。
        不设置 permission 限制，所有登录用户均可访问。

        :return: 侧栏导航项
        """
        if not self.get_state():
            return []
        return [
            {
                "nav_key": "main",
                "title": "OIDC 认证",
                "icon": "mdi-openid",
                "section": "system",
                "order": 47,
            }
        ]

    def stop_service(self):
        """
        停止插件服务。
        """
        with self._state_lock:
            self._states.clear()
            self._callback_results.clear()

    def public_status(self) -> schemas.Response:
        """
        查询匿名可见的 OIDC 登录状态。

        :return: 公开状态响应
        """
        return schemas.Response(
            success=True,
            data={
                "enabled": self._is_login_ready(),
                "name": self._config.get("provider_name") or "OIDC 登录",
                "icon": "mdi-openid",
            },
        )

    async def authorize(
        self, request: Request, nonce: Optional[str] = None
    ) -> RedirectResponse:
        """
        发起 OIDC 登录授权。

        :param request: 当前请求
        :param nonce: 登录页生成的一次性标识，用于回调结果轮询兜底
        :return: IdP 授权跳转响应
        """
        self._ensure_login_ready()
        state = self._create_state(action="login", nonce=nonce or "")
        redirect_uri = self._callback_url(request)
        authorize_url = await self._build_authorize_url(
            redirect_uri=redirect_uri, state=state
        )
        return RedirectResponse(authorize_url)

    async def callback(
        self,
        request: Request,
        code: Optional[str] = None,
        state: Optional[str] = None,
        error: Optional[str] = None,
        error_description: Optional[str] = None,
    ) -> HTMLResponse:
        """
        处理 OIDC 登录或绑定回调。

        :param request: 当前请求
        :param code: 授权码
        :param state: CSRF state
        :param error: IdP 返回的错误码
        :param error_description: IdP 返回的错误描述
        :return: 回调 HTML
        """
        state_data = self._pop_state(state) if state else None
        action = (state_data or {}).get("action")
        nonce = str((state_data or {}).get("nonce") or "")
        event_type = "oidcauth_bind_callback" if action == "bind" else "oidcauth_callback"

        def fail(error_code: str, message: str) -> HTMLResponse:
            """记录失败结果并渲染错误回调页，供发起页轮询拿到真实原因。"""
            self._store_callback_result(
                nonce,
                {
                    "success": False,
                    "error": error_code,
                    "message": message,
                    "data": {},
                },
            )
            return self._callback_html(
                False, error_code, message, event_type=event_type
            )

        if error:
            return fail("oidc_error", error_description or error)
        if not code or not state_data:
            return fail(
                "oidc_invalid_callback", "OIDC 回调参数不完整或 state 已过期"
            )
        try:
            redirect_uri = self._callback_url(request)
            token_data = await self._exchange_code(code=code, redirect_uri=redirect_uri)
            userinfo = await self._fetch_userinfo(token_data)
            sub = str(userinfo.get("sub") or "")
            if not sub:
                return fail("oidc_no_sub", "OIDC 用户信息缺少 sub")
            if action == "bind":
                return self._handle_bind_callback(
                    state_data=state_data, userinfo=userinfo, sub=sub, nonce=nonce
                )
            return self._handle_login_callback(
                userinfo=userinfo, sub=sub, nonce=nonce
            )
        except Exception as err:
            logger.error(f"OIDC 回调处理失败: {err}", exc_info=True)
            self._store_callback_result(
                nonce,
                {
                    "success": False,
                    "error": "oidc_error",
                    "message": str(err),
                    "data": {},
                },
            )
            return self._callback_html(False, "oidc_error", str(err), event_type=event_type)

    def status(
        self, current_user: User = Depends(get_current_active_user)
    ) -> schemas.Response:
        """
        查询当前用户绑定状态和管理员配置。

        :param current_user: 当前登录用户
        :return: 插件状态响应
        """
        binding = self._get_user_binding(current_user.id)
        data: Dict[str, Any] = {
            "public": {
                "enabled": self._is_login_ready(),
                "name": self._config.get("provider_name") or "OIDC 登录",
                "redirect_uri": self._configured_or_display_redirect_uri(),
            },
            "binding": {
                "bound": bool(binding),
                "sub": (binding or {}).get("sub"),
                "masked_sub": self._mask_sub((binding or {}).get("sub")),
                "username": (binding or {}).get("username"),
                "email": (binding or {}).get("email"),
                "local_username": current_user.name,
            },
            "plugin_version": self.plugin_version,
            "is_superuser": bool(current_user.is_superuser),
        }
        if current_user.is_superuser:
            data["config"] = self._config.copy()
        return schemas.Response(success=True, data=data)

    def save_config_api(
        self, config: dict, current_user: User = Depends(get_current_active_user)
    ) -> schemas.Response:
        """
        保存 OIDC 插件配置。

        :param config: 前端提交的配置
        :param current_user: 当前登录用户
        :return: 保存结果
        """
        if not current_user.is_superuser:
            raise HTTPException(status_code=403, detail="用户权限不足")
        normalized = self._normalize_config(config or {})
        self._config = normalized
        self._enabled = bool(normalized.get("enabled"))
        self.update_config(normalized)

        return schemas.Response(success=True, data={"config": normalized})

    async def test_api(
        self, body: dict, current_user: User = Depends(get_current_active_user)
    ) -> schemas.Response:
        """
        测试 OIDC Provider 发现文档。

        :param body: 待测试配置
        :param current_user: 当前登录用户
        :return: 测试结果
        """
        if not current_user.is_superuser:
            raise HTTPException(status_code=403, detail="用户权限不足")
        test_config = self._normalize_config({**self._config, **(body or {})})
        try:
            discovery = await self._get_discovery(test_config)
            missing = [
                key
                for key in (
                    "authorization_endpoint",
                    "token_endpoint",
                    "userinfo_endpoint",
                )
                if not discovery.get(key)
            ]
            if missing:
                return schemas.Response(
                    success=False, message=f"发现文档缺少端点: {', '.join(missing)}"
                )
            return schemas.Response(success=True, message="OIDC Provider 连接正常")
        except Exception as err:
            return schemas.Response(success=False, message=str(err))

    async def bind_start(
        self,
        request: Request,
        nonce: Optional[str] = None,
        current_user: User = Depends(get_current_active_user),
    ) -> schemas.Response:
        """
        发起当前用户的 OIDC 绑定流程。

        :param request: 当前请求
        :param nonce: 绑定页生成的一次性标识，用于回调结果轮询兜底
        :param current_user: 当前登录用户
        :return: 授权地址
        """
        self._ensure_login_ready()
        if self._get_user_binding(current_user.id):
            return schemas.Response(success=False, message="当前用户已绑定 OIDC 账号")
        state = self._create_state(
            action="bind", user_id=current_user.id, nonce=nonce or ""
        )
        redirect_uri = self._callback_url(request)
        authorize_url = await self._build_authorize_url(
            redirect_uri=redirect_uri, state=state
        )
        return schemas.Response(success=True, data={"authorize_url": authorize_url})

    def unbind(
        self, current_user: User = Depends(get_current_active_user)
    ) -> schemas.Response:
        """
        解绑当前用户的 OIDC 账号。

        :param current_user: 当前登录用户
        :return: 解绑结果
        """
        binding = self._get_user_binding(current_user.id)
        if not binding:
            return schemas.Response(success=False, message="当前用户未绑定 OIDC 账号")
        self.del_data(
            self._sub_key(binding.get("issuer") or "", binding.get("sub") or "")
        )
        self.del_data(self._user_key(current_user.id))
        return schemas.Response(success=True)

    def _normalize_config(self, config: dict) -> Dict[str, Any]:
        """
        规范化插件配置。

        :param config: 原始配置
        :return: 规范化后的配置
        """
        return {
            "enabled": bool(config.get("enabled")),  # 是否启用 OIDC 登录
            "provider_name": str(config.get("provider_name") or "OIDC 登录"),  # 登录入口名称
            "issuer": str(config.get("issuer") or "").strip().rstrip("/"),  # OIDC 签发者 URL
            "client_id": str(config.get("client_id") or "").strip(),  # 客户端 ID
            "client_secret": str(config.get("client_secret") or ""),  # 客户端密钥
            "scopes": str(config.get("scopes") or "openid profile email").strip(),  # 请求的 scopes
            "redirect_uri": str(config.get("redirect_uri") or "").strip(),  # 回调地址覆盖（选填）
            "username_claim": str(
                config.get("username_claim") or "preferred_username"  # 用户名 claim
            ).strip(),
            "email_claim": str(config.get("email_claim") or "email").strip(),  # 邮箱 claim
            "allow_auto_bind_by_username": bool(
                config.get("allow_auto_bind_by_username")  # 允许按用户名自动绑定
            ),
            "use_proxy": bool(config.get("use_proxy")),  # 是否使用 MP 全局代理（默认 False=直连，兼容内网 Provider）
        }

    def _is_login_ready(self) -> bool:
        """
        判断 OIDC 登录是否具备最小可用配置。

        :return: 是否可用
        """
        return bool(
            self._enabled
            and self._config.get("issuer")
            and self._config.get("client_id")
            and self._config.get("client_secret")
        )

    def _ensure_login_ready(self) -> None:
        """
        确认 OIDC 登录已可用。
        """
        if not self._is_login_ready():
            raise HTTPException(status_code=400, detail="OIDC 登录未启用或配置不完整")

    def _proxy_kwargs(self) -> Dict[str, Any]:
        """
        根据配置返回 httpx 客户端代理参数。

        默认不使用 MoviePilot 全局代理（直连），以兼容内网/局域网
        OIDC Provider；当 Provider 位于外网、必须走代理才能访问时，
        在插件配置中开启「使用代理」后才会附加 MP 的 PROXY_HOST。
        """
        if self._config.get("use_proxy"):
            return {"proxy": settings.PROXY_HOST or None}
        return {}

    async def _get_discovery(self, config: Optional[dict] = None) -> dict:
        """
        获取 OIDC Provider 发现文档。

        :param config: 指定配置，未传入时使用当前配置
        :return: 发现文档
        """
        oidc_config = config or self._config
        issuer = str(oidc_config.get("issuer") or "").rstrip("/")
        if not issuer:
            raise ValueError("OIDC issuer 未配置")
        discovery_url = (
            issuer
            if issuer.endswith("/.well-known/openid-configuration")
            else f"{issuer}/.well-known/openid-configuration"
        )
        async with httpx.AsyncClient(
            timeout=10.0, **self._proxy_kwargs()
        ) as client:
            response = await client.get(discovery_url)
            response.raise_for_status()
            return response.json()

    async def _build_authorize_url(self, redirect_uri: str, state: str) -> str:
        """
        构造 OIDC 授权地址。

        :param redirect_uri: 回调地址
        :param state: CSRF state
        :return: 授权地址
        """
        discovery = await self._get_discovery()
        authorization_endpoint = discovery.get("authorization_endpoint")
        if not authorization_endpoint:
            raise ValueError("OIDC 发现文档缺少 authorization_endpoint")
        params = {
            "client_id": self._config.get("client_id"),
            "response_type": "code",
            "scope": self._config.get("scopes") or "openid profile email",
            "redirect_uri": redirect_uri,
            "state": state,
        }
        return f"{authorization_endpoint}?{urlencode(params)}"

    async def _exchange_code(self, code: str, redirect_uri: str) -> dict:
        """
        使用授权码换取 Token。

        :param code: 授权码
        :param redirect_uri: 回调地址
        :return: Token 响应
        """
        discovery = await self._get_discovery()
        token_endpoint = discovery.get("token_endpoint")
        if not token_endpoint:
            raise ValueError("OIDC 发现文档缺少 token_endpoint")
        async with httpx.AsyncClient(
            timeout=10.0, **self._proxy_kwargs()
        ) as client:
            response = await client.post(
                token_endpoint,
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": self._config.get("client_id"),
                    "client_secret": self._config.get("client_secret"),
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            response.raise_for_status()
            return response.json()

    async def _fetch_userinfo(self, token_data: dict) -> dict:
        """
        使用 Access Token 获取用户信息。

        :param token_data: Token 响应
        :return: 用户信息
        """
        access_token = token_data.get("access_token")
        if not access_token:
            raise ValueError("OIDC Token 响应缺少 access_token")
        discovery = await self._get_discovery()
        userinfo_endpoint = discovery.get("userinfo_endpoint")
        if not userinfo_endpoint:
            raise ValueError("OIDC 发现文档缺少 userinfo_endpoint")
        async with httpx.AsyncClient(
            timeout=10.0, **self._proxy_kwargs()
        ) as client:
            response = await client.get(
                userinfo_endpoint, headers={"Authorization": f"Bearer {access_token}"}
            )
            response.raise_for_status()
            return response.json()

    def _handle_login_callback(
        self, userinfo: dict, sub: str, nonce: str = ""
    ) -> HTMLResponse:
        """
        处理 OIDC 登录回调。

        回调结果同时按前端 ``nonce`` 缓存一份，供登录页在 postMessage 丢失时轮询兜底。

        :param userinfo: OIDC 用户信息
        :param sub: OIDC subject
        :param nonce: 登录页生成的一次性标识
        :return: 回调 HTML
        """
        def finish(
            success: bool,
            error: Optional[str] = None,
            message: Optional[str] = None,
            data: Optional[dict] = None,
        ) -> HTMLResponse:
            """记录登录结果并渲染回调 HTML。"""
            self._store_callback_result(
                nonce,
                {
                    "success": success,
                    "error": error,
                    "message": message,
                    "data": data or {},
                },
            )
            return self._callback_html(success, error, message, data=data)

        issuer = self._config.get("issuer") or ""
        binding = self.get_data(self._sub_key(issuer, sub))
        user = (
            self._get_user_by_id((binding or {}).get("user_id")) if binding else None
        )
        if not user and self._config.get("allow_auto_bind_by_username"):
            user = self._auto_bind_by_username(userinfo=userinfo, sub=sub)
        if not user:
            return finish(
                False, "oidc_unbound", "该 OIDC 账号尚未绑定 MoviePilot 用户"
            )
        if not user.is_active:
            return finish(False, "user_inactive", "用户已被禁用")
        ticket = create_plugin_auth_ticket(
            user_id=user.id,
            provider_id=f"{self._PLUGIN_ID}:oidc",
            metadata={"sub": sub, "issuer": issuer},
        )
        return finish(True, data={"ticket": ticket, "nonce": nonce})

    def _handle_bind_callback(
        self, state_data: dict, userinfo: dict, sub: str, nonce: str = ""
    ) -> HTMLResponse:
        """
        处理 OIDC 绑定回调。

        回调结果同样按前端 ``nonce`` 缓存一份，供绑定页在 postMessage 丢失时轮询兜底，
        从而把「已绑定其他用户 / 用户不存在 / 已过期」等真实原因展示出来。

        :param state_data: state 中保存的绑定上下文
        :param userinfo: OIDC 用户信息
        :param sub: OIDC subject
        :param nonce: 绑定页生成的一次性标识
        :return: 回调 HTML
        """
        def finish(
            success: bool,
            error: Optional[str] = None,
            message: Optional[str] = None,
            data: Optional[dict] = None,
        ) -> HTMLResponse:
            """记录绑定结果并渲染回调 HTML。"""
            self._store_callback_result(
                nonce,
                {
                    "success": success,
                    "error": error,
                    "message": message,
                    "data": data or {},
                },
            )
            return self._callback_html(
                success,
                error,
                message,
                data=data,
                event_type="oidcauth_bind_callback",
            )

        user_id = state_data.get("user_id")
        user = self._get_user_by_id(user_id)
        if not user or not user.is_active:
            return finish(False, "bind_user_invalid", "绑定用户不存在或已禁用")
        issuer = self._config.get("issuer") or ""
        existing = self.get_data(self._sub_key(issuer, sub))
        if existing and existing.get("user_id") != user.id:
            return finish(False, "bind_conflict", "该 OIDC 账号已绑定其他用户")
        if self._get_user_binding(user.id):
            return finish(False, "already_bound", "当前用户已绑定 OIDC 账号")
        binding = self._binding_payload(user_id=user.id, userinfo=userinfo, sub=sub)
        self.save_data(self._user_key(user.id), binding)
        self.save_data(self._sub_key(issuer, sub), binding)
        return finish(True, data={"bound": True})

    def _auto_bind_by_username(self, userinfo: dict, sub: str) -> Optional[Any]:
        """
        按用户名 claim 自动绑定已有用户。

        :param userinfo: OIDC 用户信息
        :param sub: OIDC subject
        :return: 绑定成功的用户
        """
        username = str(
            userinfo.get(self._config.get("username_claim") or "preferred_username")
            or ""
        ).strip()
        if not username:
            return None
        user = self._get_user_by_name(username)
        if not user or not user.is_active or self._get_user_binding(user.id):
            return None
        binding = self._binding_payload(user_id=user.id, userinfo=userinfo, sub=sub)
        issuer = self._config.get("issuer") or ""
        self.save_data(self._user_key(user.id), binding)
        self.save_data(self._sub_key(issuer, sub), binding)
        return user

    @staticmethod
    def _get_user_by_id(user_id: Optional[int]) -> Optional[Any]:
        """
        通过宿主 V2/V3 兼容数据访问层按 ID 查询用户。

        V3 的宿主 Model 查询要求调用方显式传入 Session，插件无法拿到请求会话，
        因此统一走 V2/V3 均保留的 ``UserOper``；V2 宿主没有同步 ``get_by_id``，
        只在该兼容分支遍历本地用户。

        :param user_id: 本地用户 ID
        :return: 用户对象；不存在时返回 None
        """
        if not user_id:
            return None
        user_oper = UserOper()
        get_by_id = getattr(user_oper, "get_by_id", None)
        if callable(get_by_id):
            # 统一转 int：PostgreSQL 下 Integer 列与字符串比较会抛 DataError
            return get_by_id(int(user_id))
        return next((user for user in user_oper.list() if user.id == int(user_id)), None)

    @staticmethod
    def _get_user_by_name(username: str) -> Optional[Any]:
        """
        通过 V2/V3 均保留的 UserOper 接口按用户名查询用户。

        :param username: 本地用户名
        :return: 用户对象；不存在时返回 None
        """
        return UserOper().get_by_name(username)

    def _binding_payload(self, user_id: int, userinfo: dict, sub: str) -> dict:
        """
        构造绑定数据。

        :param user_id: 本地用户 ID
        :param userinfo: OIDC 用户信息
        :param sub: OIDC subject
        :return: 绑定数据
        """
        return {
            "user_id": user_id,
            "issuer": self._config.get("issuer") or "",
            "sub": sub,
            "username": userinfo.get(
                self._config.get("username_claim") or "preferred_username"
            ),
            "email": userinfo.get(self._config.get("email_claim") or "email"),
            "updated_at": int(time.time()),
        }

    def _create_state(
        self, action: str, user_id: Optional[int] = None, nonce: str = ""
    ) -> str:
        """
        创建并缓存 OIDC state。

        :param action: login 或 bind
        :param user_id: 绑定用户 ID
        :param nonce: 登录页生成的一次性标识，仅登录回调使用
        :return: state 字符串
        """
        state = secrets.token_urlsafe(32)
        with self._state_lock:
            self._cleanup_states()
            self._states[state] = {
                "action": action,
                "user_id": user_id,
                "nonce": nonce,
                "created_at": time.time(),
            }
        return state

    def _pop_state(self, state: str) -> Optional[dict]:
        """
        取出并删除 OIDC state。

        :param state: state 字符串
        :return: state 数据
        """
        with self._state_lock:
            data = self._states.pop(state, None)
            self._cleanup_states()
        if not data:
            return None
        if time.time() - float(data.get("created_at") or 0) > self._STATE_TTL_SECONDS:
            return None
        return data

    def _cleanup_states(self) -> None:
        """
        清理过期 state。
        """
        now = time.time()
        expired = [
            key
            for key, value in self._states.items()
            if now - float(value.get("created_at") or 0) > self._STATE_TTL_SECONDS
        ]
        for key in expired:
            self._states.pop(key, None)

    def _store_callback_result(self, nonce: str, payload: dict) -> None:
        """
        按前端 nonce 缓存回调结果，供登录页/绑定页轮询兜底。

        :param nonce: 发起页生成的一次性标识；为空表示前端不支持轮询，不缓存
        :param payload: 回调结果（success/error/message/data）
        """
        if not nonce:
            return
        with self._state_lock:
            self._cleanup_callback_results()
            self._callback_results[str(nonce)] = {
                **payload,
                "created_at": time.time(),
            }

    def _cleanup_callback_results(self) -> None:
        """
        清理过期的回调结果，避免内存累积。
        """
        now = time.time()
        expired = [
            key
            for key, value in self._callback_results.items()
            if now - float(value.get("created_at") or 0) > self._STATE_TTL_SECONDS
        ]
        for key in expired:
            self._callback_results.pop(key, None)

    def _get_callback_result(self, nonce: str) -> schemas.Response:
        """
        读取指定 nonce 的回调结果。

        :param nonce: 发起页生成的一次性标识
        :return: ``status=pending`` 表示回调尚未完成；``status=done`` 时附带结果
        """
        with self._state_lock:
            self._cleanup_callback_results()
            result = dict(self._callback_results.get(str(nonce)) or {})
        if not result:
            return schemas.Response(success=True, data={"status": "pending"})
        result.pop("created_at", None)
        return schemas.Response(success=True, data={"status": "done", **result})

    def login_result(self, nonce: str = "") -> schemas.Response:
        """
        查询指定 nonce 的 OIDC 登录回调结果。

        登录页在 postMessage 丢失时按 nonce 轮询本接口拿票据，避免弹窗关闭后
        无法完成登录（IdP 的 COOP 等策略会切断 window.opener）。

        :param nonce: 登录页生成的一次性标识
        :return: 回调结果；尚未完成时返回 pending
        """
        return self._get_callback_result(nonce)

    def bind_result(self, nonce: str = "") -> schemas.Response:
        """
        查询指定 nonce 的 OIDC 绑定回调结果。

        绑定页在 postMessage 丢失时按 nonce 轮询本接口，把真实失败原因
        （已绑定其他用户、用户不存在、state 过期等）展示出来，而不是统一提示窗口关闭。

        :param nonce: 绑定页生成的一次性标识
        :return: 回调结果；尚未完成时返回 pending
        """
        return self._get_callback_result(nonce)

    def _callback_url(self, request: Request) -> str:
        """
        生成 OIDC 回调地址。

        :param request: 当前请求
        :return: 回调地址
        """
        if self._config.get("redirect_uri"):
            return self._config["redirect_uri"]
        path = f"{settings.API_V1_STR}/plugin/{self._PLUGIN_ID}/callback"
        if settings.MP_DOMAIN(path):
            return settings.MP_DOMAIN(path)
        return f"{str(request.base_url).rstrip('/')}{path}"

    def _configured_or_display_redirect_uri(self) -> str:
        """
        获取展示用回调地址。

        :return: 回调地址或默认路径
        """
        return (
            self._config.get("redirect_uri")
            or f"{settings.API_V1_STR}/plugin/{self._PLUGIN_ID}/callback"
        )

    def _get_user_binding(self, user_id: int) -> Optional[dict]:
        """
        获取用户绑定信息。

        :param user_id: 本地用户 ID
        :return: 绑定信息
        """
        return self.get_data(self._user_key(user_id))

    @staticmethod
    def _user_key(user_id: int) -> str:
        """
        构造用户绑定数据键。

        :param user_id: 本地用户 ID
        :return: 数据键
        """
        return f"binding:user:{user_id}"

    @staticmethod
    def _sub_key(issuer: str, sub: str) -> str:
        """
        构造 OIDC subject 反查数据键。

        :param issuer: OIDC issuer
        :param sub: OIDC subject
        :return: 数据键
        """
        digest = hashlib.sha256(f"{issuer}|{sub}".encode("utf-8")).hexdigest()
        return f"binding:sub:{digest}"

    @staticmethod
    def _mask_sub(sub: Optional[str]) -> str:
        """
        脱敏 OIDC subject。

        :param sub: OIDC subject
        :return: 脱敏字符串
        """
        if not sub:
            return ""
        value = str(sub)
        return f"{value[:6]}***" if len(value) > 6 else f"{value}***"

    def _callback_html(
        self,
        success: bool,
        error: Optional[str] = None,
        message: Optional[str] = None,
        data: Optional[dict] = None,
        event_type: str = "oidcauth_callback",
    ) -> HTMLResponse:
        """
        构造回调 HTML，通过 postMessage / 广播 / localStorage 多通道通知插件联邦页面。

        IdP 可能通过 COOP 等策略切断 ``window.opener``，因此同时写入
        BroadcastChannel 与 localStorage，并由登录页轮询 ``/login-result`` 兜底；
        弹窗无论投递是否成功都会自动关闭，避免用户停留在空白页。

        :param success: 是否成功
        :param error: 错误码
        :param message: 错误信息
        :param data: 成功数据
        :param event_type: postMessage 事件类型
        :return: HTML 响应
        """
        payload = {
            "type": event_type,
            "success": success,
            "error": error,
            "message": message,
            "data": data or {},
        }
        payload_json = json.dumps(payload, ensure_ascii=False)
        html = f"""<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>OIDC Callback</title>
<style>
  * {{ margin:0; padding:0; box-sizing:border-box; }}
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f5f5f5; min-height: 100vh; display: flex; align-items: center; justify-content: center; }}
  .close-btn {{ position: fixed; top: 12px; right: 16px; width: 36px; height: 36px; border: none; background: rgba(0,0,0,0.06); border-radius: 50%; cursor: pointer; display: flex; align-items: center; justify-content: center; font-size: 20px; color: #666; transition: background 0.2s, color 0.2s; }}
  .close-btn:hover {{ background: rgba(0,0,0,0.12); color: #333; }}
  .msg {{ padding: 24px; text-align: center; color: #333; font-size: 16px; }}
</style>
</head>
<body>
<button class="close-btn" onclick="window.close()" title="关闭">&#x2715;</button>
<div class="msg" id="msg"></div>
<script>
(function() {{
  var payload = {payload_json};
  var msg = document.getElementById('msg');
  var delivered = false;
  try {{
    if (window.opener && !window.opener.closed) {{
      window.opener.postMessage(payload, window.location.origin);
      delivered = true;
    }}
  }} catch (err) {{}}
  try {{
    if (typeof BroadcastChannel === 'function') {{
      var channel = new BroadcastChannel('moviepilot-oidcauth');
      channel.postMessage(payload);
      channel.close();
    }}
  }} catch (err) {{}}
  try {{
    window.localStorage.setItem('moviepilot-oidcauth:last-payload', JSON.stringify(payload));
  }} catch (err) {{}}
  if (msg) {{
    msg.innerText = payload.success
      ? '认证完成，正在返回 MoviePilot…'
      : (payload.message || '认证失败，请返回 MoviePilot 重试');
  }}
  if (window.opener && delivered) {{
    setTimeout(function() {{ try {{ window.close(); }} catch (err) {{}} }}, 300);
  }} else {{
    setTimeout(function() {{ try {{ window.close(); }} catch (err) {{}} }}, 800);
  }}
}})();
</script>
</body>
</html>"""
        return HTMLResponse(content=html)
