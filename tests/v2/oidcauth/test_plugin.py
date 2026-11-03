"""OidcAuth v0.3.6 的 V2/V3 宿主兼容回归测试。

覆盖 Lead 在 v0.3.6 引入的兼容修复：

1. ``_load_auth_ticket_factory()`` 依次探测 ``app.core.auth`` → ``app.core.auth_bridge``，
   并把结果绑定为模块级 ``create_plugin_auth_ticket``；
2. 登录 / 绑定 / 自动绑定三个回调不再调用 ``User.get(db=None, ...)``，统一经
   ``UserOper`` 查询用户；
3. 旧 V2 ``UserOper`` 没有同步 ``get_by_id`` 时，退化为 ``list()`` 遍历；
4. 用户 ID 统一转 ``int``（PostgreSQL 下 Integer 列不接受字符串比较）。

用法：全部用例用 ``object.__new__`` 构造插件并替换宿主数据层，不触碰真实数据库与网络。
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from app.plugins import oidcauth


def _make_plugin(binding: dict | None = None):
    """用 ``object.__new__`` 构造插件实例并注入回调所需的最小依赖。

    :param binding: ``get_data`` 对 ``binding:sub:*`` 键返回的值（模拟已绑定记录）
    :return: (插件实例, 用于接收 ``save_data`` 写入的字典)
    """
    plugin = object.__new__(oidcauth.OidcAuth)
    plugin._config = {
        "issuer": "https://issuer.example",
        "allow_auto_bind_by_username": False,
        "username_claim": "preferred_username",
        "email_claim": "email",
        "use_proxy": False,
    }
    saved: dict = {}
    plugin._callback_results = {}
    plugin._state_lock = threading.RLock()
    plugin.get_data = lambda key: binding if str(key).startswith("binding:sub:") else None
    plugin.save_data = lambda key, value: saved.__setitem__(key, value)
    plugin._get_user_binding = lambda _user_id: None
    return plugin, saved


def test_plugin_version_is_0_3_7() -> None:
    """修复与主题功能随 v0.3.7 发布，版本号必须在代码中体现。"""
    assert oidcauth.OidcAuth.plugin_version == "0.3.7"


def test_auth_ticket_factory_defaults_to_host_module() -> None:
    """默认环境下模块级票据工厂必须是宿主真实实现，而不是插件自带副本。"""
    try:
        # 新版宿主（V3 兼容层）仍保留旧模块路径 app.core.auth
        from app.core.auth import create_plugin_auth_ticket as host_factory
    except ImportError:  # pragma: no cover - 仅在宿主已删除旧模块名时生效
        from app.application.security.auth import (
            create_plugin_auth_ticket as host_factory,
        )

    assert oidcauth.create_plugin_auth_ticket is host_factory
    assert callable(oidcauth.create_plugin_auth_ticket)
    # 动态加载函数与模块级绑定必须指向同一对象
    assert oidcauth._load_auth_ticket_factory() is host_factory


def test_auth_ticket_factory_falls_back_to_legacy_module(monkeypatch) -> None:
    """``app.core.auth`` 缺失时应回退到旧版 ``app.core.auth_bridge``。"""

    def legacy_factory(*_args, **_kwargs) -> str:
        """返回旧版认证模块生成的模拟票据。"""
        return "legacy-ticket"

    def fake_import_module(module_name: str):
        """模拟新版模块缺失、旧版模块可用的宿主环境。"""
        if module_name == "app.core.auth":
            raise ModuleNotFoundError(name=module_name)
        return type(
            "LegacyAuthModule",
            (),
            {"create_plugin_auth_ticket": legacy_factory},
        )

    monkeypatch.setattr(oidcauth, "import_module", fake_import_module)

    assert oidcauth._load_auth_ticket_factory() is legacy_factory


def test_auth_ticket_factory_raises_when_no_module_provides_it(monkeypatch) -> None:
    """两个候选模块都缺失时应显式抛 ImportError，而不是静默返回 None。"""

    def fake_import_module(module_name: str):
        """模拟宿主完全没有认证模块。"""
        raise ModuleNotFoundError(name=module_name)

    monkeypatch.setattr(oidcauth, "import_module", fake_import_module)

    with pytest.raises(ImportError):
        oidcauth._load_auth_ticket_factory()


def test_auth_ticket_factory_propagates_unrelated_import_error(monkeypatch) -> None:
    """候选模块内部依赖缺失时必须原样上抛，不能被兼容分支吞掉。"""

    def fake_import_module(module_name: str):
        """模拟认证模块自身因其他依赖导入失败。"""
        raise ModuleNotFoundError(name="some_missing_dependency")

    monkeypatch.setattr(oidcauth, "import_module", fake_import_module)

    with pytest.raises(ModuleNotFoundError) as err:
        oidcauth._load_auth_ticket_factory()
    assert err.value.name == "some_missing_dependency"


def test_oidc_callbacks_query_users_through_compatible_oper(monkeypatch) -> None:
    """登录、绑定与自动绑定都应通过 V3 可用的 UserOper 查询用户。"""
    user = SimpleNamespace(id=7, name="alice", is_active=True)
    queried_ids = []
    queried_names = []

    class FakeUserOper:
        """记录 OIDC 回调发起的用户查询。"""

        def get_by_id(self, user_id: int):
            """按 ID 返回测试用户。"""
            queried_ids.append(user_id)
            return user

        def get_by_name(self, username: str):
            """按用户名返回测试用户。"""
            queried_names.append(username)
            return user

    plugin, saved = _make_plugin(binding={"user_id": user.id})
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)
    monkeypatch.setattr(
        oidcauth, "create_plugin_auth_ticket", lambda **_kwargs: "test-ticket"
    )

    login_response = plugin._handle_login_callback(
        userinfo={"preferred_username": user.name},
        sub="subject-1",
    )
    bind_response = plugin._handle_bind_callback(
        state_data={"user_id": user.id},
        userinfo={"preferred_username": user.name},
        sub="subject-1",
    )
    auto_bound_user = plugin._auto_bind_by_username(
        userinfo={"preferred_username": user.name},
        sub="subject-2",
    )

    assert login_response.status_code == 200
    assert "test-ticket" in login_response.body.decode("utf-8")
    assert bind_response.status_code == 200
    assert '"bound": true' in bind_response.body.decode("utf-8")
    assert auto_bound_user is user
    # 登录与绑定各按 ID 查一次，自动绑定按用户名查一次
    assert queried_ids == [user.id, user.id]
    assert queried_names == [user.name]
    # 绑定与自动绑定都应写入双向绑定数据（两次写同一 user 键，故为 3 个键）
    issuer = plugin._config["issuer"]
    assert set(saved) == {
        plugin._user_key(user.id),
        plugin._sub_key(issuer, "subject-1"),
        plugin._sub_key(issuer, "subject-2"),
    }


def test_user_lookup_falls_back_for_legacy_v2_oper(monkeypatch) -> None:
    """旧版 V2 UserOper 缺少 get_by_id 时仍应能按 ID 找到用户。"""
    expected_user = SimpleNamespace(id=7)
    list_calls = []

    class FakeLegacyUserOper:
        """模拟仅提供 list 的旧版 V2 用户访问对象。"""

        def list(self):
            """返回少量测试用户供兼容分支筛选。"""
            list_calls.append(True)
            return [SimpleNamespace(id=3), expected_user, SimpleNamespace(id=9)]

    monkeypatch.setattr(oidcauth, "UserOper", FakeLegacyUserOper)

    assert oidcauth.OidcAuth._get_user_by_id(7) is expected_user
    # 字符串 ID 走同样的 int 归一后应命中
    assert oidcauth.OidcAuth._get_user_by_id("7") is expected_user
    # 不存在 ID / 空 ID 均返回 None
    assert oidcauth.OidcAuth._get_user_by_id(404) is None
    assert oidcauth.OidcAuth._get_user_by_id(0) is None
    assert oidcauth.OidcAuth._get_user_by_id(None) is None
    # 只有 3 次有效查询会触发全表遍历，空 ID 不查库
    assert len(list_calls) == 3


def test_get_user_by_id_coerces_string_id_for_sync_oper(monkeypatch) -> None:
    """V3 UserOper 的 get_by_id 必须收到 int，避免 PostgreSQL 类型比较报错。"""
    user = SimpleNamespace(id=7)
    recorded = []

    class FakeUserOper:
        """记录 get_by_id 收到的实参类型。"""

        def get_by_id(self, user_id: int):
            """按 ID 返回测试用户。"""
            recorded.append(user_id)
            return user if user_id == 7 else None

    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)

    assert oidcauth.OidcAuth._get_user_by_id("7") is user
    assert recorded == [7]


def test_get_user_by_id_prefers_oper_and_skips_full_scan(monkeypatch) -> None:
    """V3 UserOper 提供 get_by_id 时不得退化为全表遍历。"""
    expected_user = SimpleNamespace(id=9)
    calls = {"list": 0}

    class ModernUserOper:
        """模拟 V3 用户访问对象：get_by_id 与 list 同时存在。"""

        def get_by_id(self, user_id: int):
            """按 ID 返回测试用户。"""
            return expected_user if user_id == 9 else None

        def list(self):
            """记录退化为全表遍历的次数。"""
            calls["list"] += 1
            return []

    monkeypatch.setattr(oidcauth, "UserOper", ModernUserOper)

    assert oidcauth.OidcAuth._get_user_by_id(9) is expected_user
    assert calls["list"] == 0


def test_get_user_by_name_returns_none_for_unknown_user(monkeypatch) -> None:
    """自动绑定按用户名查询时，UserOper 返回 None 应原样传递。"""
    recorded = []

    class FakeUserOper:
        """模拟查不到任何用户。"""

        def get_by_name(self, username: str):
            """记录用户名并返回 None。"""
            recorded.append(username)
            return None

    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)

    assert oidcauth.OidcAuth._get_user_by_name("ghost") is None
    assert recorded == ["ghost"]


def test_inactive_user_login_is_rejected_without_ticket(monkeypatch) -> None:
    """禁用用户不应签发票据，回调应走 user_inactive 分支。"""
    user = SimpleNamespace(id=11, name="bob", is_active=False)

    class FakeUserOper:
        """固定返回禁用用户。"""

        def get_by_id(self, _user_id: int):
            """按 ID 返回禁用用户。"""
            return user

    plugin, _saved = _make_plugin(binding={"user_id": user.id})
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)
    monkeypatch.setattr(
        oidcauth,
        "create_plugin_auth_ticket",
        lambda **_kwargs: pytest.fail("禁用用户不应签发票据"),
    )

    response = plugin._handle_login_callback(
        userinfo={"preferred_username": user.name},
        sub="subject-9",
    )

    assert response.status_code == 200
    assert '"error": "user_inactive"' in response.body.decode("utf-8")


def test_bind_callback_rejects_missing_user(monkeypatch) -> None:
    """绑定目标用户不存在时应返回 bind_user_invalid，且不写绑定数据。"""

    class FakeUserOper:
        """模拟查不到任何用户。"""

        def get_by_id(self, _user_id: int):
            """始终返回 None。"""
            return None

    plugin, saved = _make_plugin(binding=None)
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)

    response = plugin._handle_bind_callback(
        state_data={"user_id": 12345},
        userinfo={"preferred_username": "ghost"},
        sub="subject-10",
    )

    assert response.status_code == 200
    assert '"error": "bind_user_invalid"' in response.body.decode("utf-8")
    assert saved == {}


def test_login_callback_stores_result_for_nonce_polling(monkeypatch) -> None:
    """登录回调结果必须按前端 nonce 缓存，供 postMessage 丢失时轮询兜底。"""
    user = SimpleNamespace(id=7, name="alice", is_active=True)

    class FakeUserOper:
        """按 ID 返回测试用户。"""

        def get_by_id(self, _user_id: int):
            """返回已绑定用户。"""
            return user

    plugin, _saved = _make_plugin(binding={"user_id": user.id})
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)
    monkeypatch.setattr(
        oidcauth, "create_plugin_auth_ticket", lambda **_kwargs: "ticket-abc"
    )

    response = plugin._handle_login_callback(
        userinfo={"preferred_username": user.name},
        sub="subject-poll",
        nonce="nonce-abc",
    )

    assert response.status_code == 200
    result = plugin.login_result("nonce-abc").data
    assert result["status"] == "done"
    assert result["success"] is True
    assert result["data"]["ticket"] == "ticket-abc"
    assert result["data"]["nonce"] == "nonce-abc"
    # 其他 nonce 尚未回调完成
    assert plugin.login_result("nonce-unknown").data == {"status": "pending"}


def test_login_callback_stores_error_result_for_nonce_polling(monkeypatch) -> None:
    """未绑定账号时，轮询接口应返回具体错误而不是一直 pending。"""

    class FakeUserOper:
        """模拟查不到用户。"""

        def get_by_id(self, _user_id: int):
            """始终返回 None。"""
            return None

    plugin, _saved = _make_plugin(binding=None)
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)

    response = plugin._handle_login_callback(
        userinfo={"preferred_username": "ghost"},
        sub="subject-unbound",
        nonce="nonce-unbound",
    )

    assert response.status_code == 200
    result = plugin.login_result("nonce-unbound").data
    assert result["status"] == "done"
    assert result["success"] is False
    assert result["error"] == "oidc_unbound"
    assert "尚未绑定" in result["message"]


def test_callback_html_delivers_through_multiple_channels() -> None:
    """回调页必须在 opener 被切断时仍提供广播与 localStorage 兜底。"""
    plugin, _saved = _make_plugin(binding=None)

    html = plugin._callback_html(True, data={"ticket": "ticket-abc"}).body.decode(
        "utf-8"
    )

    assert "BroadcastChannel" in html
    assert "moviepilot-oidcauth:last-payload" in html
    assert "window.close" in html
    assert "ticket-abc" in html


def test_bind_callback_stores_error_result_for_nonce_polling(monkeypatch) -> None:
    """绑定失败时服务端按 nonce 缓存真实错误，供绑定页轮询展示。"""
    user = SimpleNamespace(id=7, name="alice", is_active=True)

    class FakeUserOper:
        """按 ID 返回测试用户。"""

        def get_by_id(self, _user_id: int):
            """返回测试用户。"""
            return user

    # 该 OIDC 身份已绑定其他用户（user_id 999 ≠ 当前用户 7）
    plugin, saved = _make_plugin(binding={"user_id": 999})
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)

    response = plugin._handle_bind_callback(
        state_data={"user_id": user.id},
        userinfo={"preferred_username": user.name},
        sub="subject-conflict",
        nonce="bind-nonce-conflict",
    )

    assert response.status_code == 200
    result = plugin.bind_result("bind-nonce-conflict").data
    assert result["status"] == "done"
    assert result["success"] is False
    assert result["error"] == "bind_conflict"
    assert "已绑定其他用户" in result["message"]
    assert saved == {}


def test_bind_callback_stores_success_result_for_nonce_polling(monkeypatch) -> None:
    """绑定成功时轮询接口返回 bound=True，并写入双向绑定数据。"""
    user = SimpleNamespace(id=7, name="alice", is_active=True)

    class FakeUserOper:
        """按 ID 返回测试用户。"""

        def get_by_id(self, _user_id: int):
            """返回测试用户。"""
            return user

    plugin, saved = _make_plugin(binding=None)
    monkeypatch.setattr(oidcauth, "UserOper", FakeUserOper)

    response = plugin._handle_bind_callback(
        state_data={"user_id": user.id},
        userinfo={"preferred_username": user.name, "email": "alice@example.com"},
        sub="subject-bind-ok",
        nonce="bind-nonce-ok",
    )

    assert response.status_code == 200
    result = plugin.bind_result("bind-nonce-ok").data
    assert result["status"] == "done"
    assert result["success"] is True
    assert result["data"] == {"bound": True}
    assert len(saved) == 2
    # 其他 nonce 尚未回调完成
    assert plugin.bind_result("bind-nonce-unknown").data == {"status": "pending"}
