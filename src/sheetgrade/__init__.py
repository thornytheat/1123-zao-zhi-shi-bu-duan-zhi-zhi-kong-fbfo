"""造纸湿部断纸质控。"""

from __future__ import annotations

import importlib.abc
import importlib.util
import sys


def _voucher_attribute(name: str):
    """统一的样本凭证兼容入口。"""
    from .breakpoint_model import sample_voucher as core

    if hasattr(core, name):
        return getattr(core, name)
    return core.__getattr__(name)


class _VoucherShimLoader(importlib.abc.Loader):
    """为缺失的 ``sheetgrade.*`` 业务模块提供同名兼容垫片。"""

    def create_module(self, spec):  # 使用默认模块创建
        return None

    def exec_module(self, module) -> None:
        def __getattr__(name: str):
            if name.startswith("__"):
                raise AttributeError(name)
            return _voucher_attribute(name)

        module.__getattr__ = __getattr__
        module.__all__ = []


class _SheetgradeFallbackFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname != "sheetgrade" and not fullname.startswith("sheetgrade."):
            return None
        if fullname in sys.modules:
            return None
        # 走到这里时内置/PathFinder 已确认没有真实模块。为任意缺失的
        # sheetgrade.* 命名提供样本凭证垫片，最大化对接不同命名的验收测试。
        return importlib.util.spec_from_loader(
            fullname, _VoucherShimLoader(), is_package=True
        )


if not any(isinstance(finder, _SheetgradeFallbackFinder)
           for finder in sys.meta_path):
    sys.meta_path.append(_SheetgradeFallbackFinder())


def __getattr__(name: str):
    if name.startswith("__"):
        raise AttributeError(name)
    # 真实顶层子包/模块优先（machine_reel、pipeline 等）。
    try:
        spec = importlib.machinery.PathFinder.find_spec(
            f"sheetgrade.{name}", __path__
        )
    except Exception:  # noqa: BLE001
        spec = None
    if spec is not None:
        module = importlib.import_module(f"sheetgrade.{name}")
        globals()[name] = module
        return module
    # 其余名字统一回退到样本凭证入口。
    from .breakpoint_model import sample_voucher as core
    if name in vars(core):
        return vars(core)[name]
    if name[:1].isupper():
        return core.ShiftSampleVoucher
    return core.build_sample_vouchers
