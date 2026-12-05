# -*- coding: utf-8 -*-
# Copyright © 2025 Song Feng.
# datamanager.py

##############################################################################
# Libraries
##############################################################################

import json
import html
import traceback

import tornado.gen
from pywebio import *                          # NOQA
from pywebio.input import *                    # NOQA
from pywebio.output import *                   # NOQA
from pywebio.pin import *                      # NOQA
from pywebio.session import *                  # NOQA

from pycluster.pycluster import Manager, UiHandler       # NOQA


##############################################################################
# Constants and Variables
##############################################################################

# 在状态表中存储 spec 的保留键。
SPEC_KEY = '__spec__'

# HTML 转义
_esc = lambda s: html.escape(str(s), quote=True)


##############################################################################
# Classes
##############################################################################

class DataManager(Manager):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.spec = {}

    # ---------------- spec 存取：走状态表 ----------------
    async def _load_spec(self) -> dict:
        try:
            v = await self.getValue(SPEC_KEY)
        except Exception as e:
            self.eLog(f"_load_spec error: {e}")
            v = None
        self.spec = v if isinstance(v, dict) else {}
        return self.spec

    async def _save_spec(self, spec: dict) -> bool:
        try:
            ok = await self.updateValue(SPEC_KEY, spec)
            if not ok:
                ok = await self.addValue(SPEC_KEY, spec)
        except Exception as e:
            self.eLog(f"_save_spec error: {e}")
            return False
        if ok:
            self.spec = spec
        return ok

    # ---------------- 数据访问 ----------------
    async def _fetch_values(self) -> dict:
        try:
            v = await self.getValues()
            if not isinstance(v, dict):
                return {}
            return {k: val for k, val in v.items() if k != SPEC_KEY}
        except Exception as e:
            self.eLog(f"_fetch_values error: {e}")
            return {}

    def _filter_values(self, values: dict) -> dict:
        """
        支持三种搜索语法：

          1. "abc"        → 键以 "abc" 开头
          2. "::xyz"      → 值（或复合数据的任一内部值）以 "xyz" 开头
          3. "abc::xyz"   → 键以 "abc" 开头 且 值以 "xyz" 开头
        """
        raw = getattr(local, 'search_text', '') or ''
        text = str(raw)
        if not text:
            return values

        if '::' in text:
            key_part, value_part = text.split('::', 1)
        else:
            key_part, value_part = text, ''

        key_part = key_part.strip()
        value_part = value_part.strip()

        if not key_part and not value_part:
            return values

        def _match_key(k) -> bool:
            if not key_part:
                return True
            return str(k).startswith(key_part)

        def _match_value(v) -> bool:
            if not value_part:
                return True
            if isinstance(v, dict):
                return any(
                    str(sv).startswith(value_part) for sv in v.values()
                )
            return str(v).startswith(value_part)

        return {
            k: v for k, v in values.items()
            if _match_key(k) and _match_value(v)
        }

    # ---------------- 类型推断 / 控件构造 / 回值转换 ----------------
    def _infer_type(self, value, spec_value) -> str:
        ref = spec_value if spec_value is not None else value
        if isinstance(ref, bool):
            return 'bool'
        if isinstance(ref, int):
            return 'int'
        if isinstance(ref, float):
            return 'float'
        return 'str'

    def _put_field(self, name: str, label: str, value, ftype: str):
        if ftype == 'bool':
            put_radio(
                name, label=label,
                options=[('是', True), ('否', False)],
                value=bool(value) if value is not None else False,
            )
        elif ftype == 'int':
            put_input(
                name, label=label, type='number',
                value=value if value is not None else '',
            )
        elif ftype == 'float':
            put_input(
                name, label=label, type='float',
                value=value if value is not None else '',
            )
        else:
            put_input(
                name, label=label,
                value='' if value is None else str(value),
            )

    def _coerce(self, raw, ftype: str):
        if ftype == 'bool':
            return bool(raw)
        if ftype == 'int':
            try:
                return int(raw) if raw not in (None, '') else 0
            except (ValueError, TypeError):
                return 0
        if ftype == 'float':
            try:
                return float(raw) if raw not in (None, '') else 0.0
            except (ValueError, TypeError):
                return 0.0
        return '' if raw is None else str(raw)

    # ---------------- 通用表单弹窗 ----------------
    async def _show_form_popup(self, title: str, fields: list,
                               indent_after: int = 0):
        """
        通用表单弹窗。

        参数:
          title:         弹窗标题
          fields:        [(safe_name, label, ftype, initial_value), ...]
          indent_after:  前 N 个字段正常渲染；剩余字段放入带左侧竖线的
                         缩进 scope 中，表达"主键 vs 内部字段"的层次关系。
                         0 表示不缩进（默认，编辑场景）。

        返回:
          - dict {safe_name: raw_value}  用户点击「💾 保存」
          - None                         用户点击「↩️ 取消」

        「🔄 重置」在弹窗内部完成，逐字段清空，不关闭弹窗、不返回。
        """
        fut = tornado.gen.Future()

        async def _on_save(_b=None):
            values = {}
            for safe, _label, _ftype, _v in fields:
                try:
                    raw = await pin[safe]
                except Exception:
                    raw = None
                values[safe] = raw
            if not fut.done():
                fut.set_result(values)
            close_popup()

        async def _on_reset(_b=None):
            """
            清空所有字段。用 pin[safe] = value 同步到 UI。
            - bool    → False
            - int/float → ''（HTML number/float 输入框的空值）
            - str     → ''
            """
            for safe, _label, ftype, _v in fields:
                try:
                    if ftype == 'bool':
                        pin[safe] = False
                    else:
                        # int/float/str 都用空字符串，number/float 输入框才能显示为空
                        pin[safe] = ''
                except Exception as e:
                    self.eLog(f"reset {safe} failed: {e}")
            toast('已重置', color='info')

        async def _on_cancel(_b=None):
            if not fut.done():
                fut.set_result(None)
            close_popup()

        # 是否需要缩进：缩进量在 [1, len(fields)-1] 之间才生效
        use_indent = 0 < indent_after < len(fields)

        with popup(title, closable=False):
            if use_indent:
                # 前半段：主键字段（正常渲染）
                for safe, label, ftype, sv in fields[:indent_after]:
                    self._put_field(safe, label, sv, ftype)

                # 后半段：内部字段（缩进 + 左侧竖线）
                with use_scope('form_inner', clear=True):
                    for safe, label, ftype, sv in fields[indent_after:]:
                        self._put_field(safe, label, sv, ftype)
            else:
                for safe, label, ftype, sv in fields:
                    self._put_field(safe, label, sv, ftype)

            put_html('<div style="height:8px;"></div>')
            put_buttons(
                [
                    {'label': '💾 保存', 'value': 'save', 'color': 'primary'},
                    {'label': '🔄 重置', 'value': 'reset'},
                    {'label': '↩️ 取消', 'value': 'cancel'},
                ],
                onclick=[_on_save, _on_reset, _on_cancel],
            )

        return await fut

    # ---------------- 规范弹窗 ----------------
    async def _do_spec(self):
        await self._load_spec()
        default_text = json.dumps(self.spec, ensure_ascii=False, indent=2)

        fut = tornado.gen.Future()

        async def _on_save(_b=None):
            try:
                text = await pin['__spec_text__']
            except Exception:
                text = ''
            text = text or ''

            if not text.strip():
                new_spec = {}
            else:
                try:
                    obj = json.loads(text)
                except Exception as e:
                    toast(f'JSON 格式错误: {e}', color='error')
                    return
                if not isinstance(obj, dict):
                    toast('规范必须是 JSON 对象', color='error')
                    return
                new_spec = obj

            if not fut.done():
                fut.set_result(new_spec)
            close_popup()

        async def _on_cancel(_b=None):
            if not fut.done():
                fut.set_result(None)
            close_popup()

        with popup('规范 (JSON)', closable=False):
            put_textarea(
                '__spec_text__',
                value=default_text,
                rows=14,
                code=True,
            )
            put_html('<div style="height:8px;"></div>')
            put_buttons(
                [
                    {'label': '💾 保存', 'value': 'save', 'color': 'primary'},
                    {'label': '↩️ 取消', 'value': 'cancel'},
                ],
                onclick=[_on_save, _on_cancel],
            )

        new_spec = await fut
        if new_spec is None:
            return

        ok = await self._save_spec(new_spec)
        toast('规范已保存' if ok else '规范保存失败',
              color='success' if ok else 'error')
        if ok:
            await self._render_home()

    # ---------------- 渲染 ----------------
    async def render_body(self):
        await self._render_home(filtered=True)

    async def _render_home(self, filtered=True):
        all_values = await self._fetch_values()
        if filtered:
            values = self._filter_values(all_values)
        else:
            values = all_values

        KEY_W = '180px'

        with use_scope('body', clear=True):
            if not values:
                put_html('<div style="padding:24px;text-align:center;'
                         'color:#999;">（无数据）</div>')
                return

            for k, v in values.items():
                if isinstance(v, dict):
                    sub = ''.join(
                        f'<div style="padding:2px 0;color:#555;">'
                        f'<b>{_esc(sk)}</b>: {_esc(sv)}</div>'
                        for sk, sv in v.items()
                    )
                    left = (
                        f'<details>'
                        f'<summary style="cursor:pointer;color:#007bff;'
                        f'font-weight:bold;">{_esc(k)}</summary>'
                        f'<div style="padding:2px 0 2px 20px;">{sub}</div>'
                        f'</details>'
                    )
                    put_row(
                        [
                            put_html(left),
                            put_buttons(
                                [
                                    {'label': '✏️', 'value': 'edit'},
                                    {'label': '🗑️', 'value': 'delete'},
                                ],
                                small=True,
                                onclick=lambda act, k=k: self.on_row_action(act, k)
                            ),
                        ],
                        size='1fr auto',
                    )
                else:
                    key_cell = (
                        f'<div style="color:#007bff;font-weight:bold;'
                        f'overflow-wrap:anywhere;">{_esc(k)}</div>'
                    )
                    value_cell = (
                        f'<div style="color:#333;'
                        f'overflow-wrap:anywhere;">{_esc(v)}</div>'
                    )
                    put_row(
                        [
                            put_html(key_cell),
                            put_html(value_cell),
                            put_buttons(
                                [
                                    {'label': '✏️', 'value': 'edit'},
                                    {'label': '🗑️', 'value': 'delete'},
                                ],
                                small=True,
                                onclick=lambda act, k=k: self.on_row_action(act, k)
                            ),
                        ],
                        size=f'{KEY_W} 1fr auto',
                    )

    # ---------------- 按钮回调 ----------------
    async def on_nav(self, view):
        if view == 'add':
            await self._do_add()
            return
        if view == 'spec':
            await self._do_spec()
            return

        local.view = 'home'
        local.search_text = ''
        try:
            pin_update('search_input', '')
        except Exception as e:
            self.eLog(f"pin_update search_input failed: {e}")
            try:
                pin['search_input'] = ''
            except Exception as e2:
                self.eLog(f"pin setitem search_input failed: {e2}")

        await self._render_home(filtered=False)

    async def on_search(self, _b=None):
        local.search_text = (await pin.search_input) or ''
        local.view = 'home'
        await self._render_home(filtered=True)

    async def on_row_action(self, act, key):
        if act == 'edit':
            await self._do_edit(key)
        elif act == 'delete':
            await self._do_delete(key)

    # ---------------- 新增（弹窗） ----------------
    async def _do_add(self):
        await self._load_spec()

        fields = [
            ('__key__', '键', 'str', ''),
        ]

        if not self.spec:
            fields.append(('__value__', '值', 'str', ''))
            indent_after = 0   # 标量数据：键和值同级，不缩进
        else:
            for i, (sk, sv) in enumerate(self.spec.items()):
                ftype = self._infer_type(None, sv)
                initial = False if ftype == 'bool' else None
                fields.append((f'f{i}', sk, ftype, initial))
            indent_after = 1   # 复合数据：主键之后整体缩进

        values = await self._show_form_popup(
            '新增数据', fields, indent_after=indent_after
        )
        if values is None:
            return

        key = str(values.get('__key__', '') or '').strip()
        if not key:
            toast('键不能为空', color='error'); return
        if key == SPEC_KEY:
            toast(f'"{SPEC_KEY}" 是保留键，请换一个', color='error'); return

        if not self.spec:
            value = self._coerce(values.get('__value__'), 'str')
        else:
            value = {}
            for i, (sk, sv) in enumerate(self.spec.items()):
                ftype = self._infer_type(None, sv)
                raw = values.get(f'f{i}')
                value[sk] = self._coerce(raw, ftype)

        ok = await self.addValue(key, value)
        toast('保存成功' if ok else '保存失败',
              color='success' if ok else 'error')
        if ok:
            await self._render_home()

    # ---------------- 编辑（弹窗） ----------------
    async def _do_edit(self, key):
        if key == SPEC_KEY:
            toast(f'"{SPEC_KEY}" 为保留键，请用 📋 视图编辑', color='error')
            return

        old = await self.getValue(key)
        if old is None and not await self.checkId(key):
            toast(f'键 "{key}" 不存在', color='error'); return

        await self._load_spec()

        fields = []
        is_dict = isinstance(old, dict)

        if is_dict:
            names = list(self.spec.keys()) if self.spec else []
            for k in old.keys():
                if k not in names:
                    names.append(k)
            for i, sk in enumerate(names):
                sv = old.get(sk, self.spec.get(sk))
                spec_v = self.spec.get(sk)
                ftype = self._infer_type(sv, spec_v)
                fields.append((f'f{i}', sk, ftype, sv))
        else:
            ftype = self._infer_type(old, None)
            fields.append(('f0', '值', ftype, old))

        # 编辑时主键已作为标题显示，表单里只有内部字段，不缩进
        values = await self._show_form_popup(f'编辑 "{key}"', fields)
        if values is None:
            return

        if is_dict:
            value = {}
            for safe, label, ftype, _v in fields:
                raw = values.get(safe)
                value[label] = self._coerce(raw, ftype)
        else:
            safe, _label, ftype, _v = fields[0]
            value = self._coerce(values.get(safe), ftype)

        ok = await self.updateValue(key, value)
        toast('更新成功' if ok else '更新失败',
              color='success' if ok else 'error')
        await self._render_home()

    # ---------------- 删除（弹窗） ----------------
    async def _do_delete(self, key):
        if key == SPEC_KEY:
            toast(f'"{SPEC_KEY}" 为保留键，不能删除', color='error')
            return

        if not await self.checkId(key):
            toast(f'键 "{key}" 不存在', color='error')
            return

        fut = tornado.gen.Future()

        async def _on_confirm(_b=None):
            if not fut.done():
                fut.set_result('yes')
            close_popup()

        async def _on_cancel(_b=None):
            if not fut.done():
                fut.set_result(None)
            close_popup()

        with popup('确认删除', closable=False):
            put_html(
                '<div style="padding:4px 0 12px 0;color:#333;font-size:16px;">'
                f'确定要删除 <b style="color:#007bff;">{_esc(key)}</b> 吗？'
                '</div>'
            )
            put_buttons(
                [
                    {'label': '🗑️ 确认删除', 'value': 'yes', 'color': 'danger'},
                    {'label': '↩️ 取消', 'value': 'cancel'},
                ],
                onclick=[_on_confirm, _on_cancel],
            )

        res = await fut
        if res != 'yes':
            # 用户取消，不做任何写库
            return

        ok = await self.delValue(key)
        toast('删除成功' if ok else '删除失败',
              color='success' if ok else 'error')
        await self._render_home()

    # ---------------- 主路由 ----------------
    @UiHandler.route("/")
    @config(theme="yeti")
    async def _(self):
        try:
            if not hasattr(local, 'view'):
                local.view = 'home'
            if not hasattr(local, 'search_text'):
                local.search_text = ''

            # ---- 全局样式 ----
            put_html(
                '<style>'
                '#pywebio-scope-body {'
                '  border: 1px solid #e2e2e2;'
                '  border-radius: 10px;'
                '  background: #ffffff;'
                '  margin-top: 4px;'
                '  padding: 8px;'
                '}'

                '#pywebio-scope-body .pywebio-scope-row {'
                '  background: #fafafa;'
                '  padding: 8px 14px;'
                '  border-radius: 6px;'
                '  margin-bottom: 6px;'
                '  align-items: flex-start !important;'
                '  transition: background .15s ease;'
                '}'
                '#pywebio-scope-body .pywebio-scope-row:last-child {'
                '  margin-bottom: 0;'
                '}'
                '#pywebio-scope-body .pywebio-scope-row:hover {'
                '  background: #f0f4f8;'
                '}'

                '#pywebio-scope-body button {'
                '  padding: 8px 14px !important;'
                '  font-size: 18px !important;'
                '  line-height: 1.2 !important;'
                '  min-height: 0 !important;'
                '  height: auto !important;'
                '  vertical-align: middle;'
                '  margin-top: 2px !important;'
                '}'

                '#pywebio-scope-body input {'
                '  font-size: 15px !important;'
                '}'

                # 弹窗内：主键之后字段的缩进容器（表达"内部字段"层次）
                '#pywebio-scope-form_inner {'
                '  padding: 4px 0 4px 16px;'
                '  border-left: 3px solid #d0e0ee;'
                '  margin: 4px 0 4px 6px;'
                '}'

                '</style>'
            )

            put_html(f'<h2 style="margin:6px 0;">'
                     f'DataManager {self._config.id}</h2>')

            put_row(
                [
                    put_buttons(
                        [
                            {'label': '🏠', 'value': 'home'},
                            {'label': '📋', 'value': 'spec'},
                            {'label': '➕', 'value': 'add'},
                        ],
                        onclick=self.on_nav
                    ),
                    put_html('<div style="width:24px;"></div>'),
                    put_input(
                        'search_input',
                        placeholder='键前缀 或 ::值前缀 或 键::值'
                    ),
                    put_button('🔍', onclick=self.on_search),
                ],
                size='auto auto 1fr auto',
            )
            put_html('<hr style="margin:8px 0;">')

            put_scope('body')

            await self._render_home(filtered=False)

            while True:
                await tornado.gen.sleep(60)

        except Exception as e:
            put_error(f"发生未知错误: {e}")
            put_error(traceback.format_exc())
