"""断纸拟合。"""
from .service import evaluate

__all__ = ["evaluate"]
from .service import compare_supporting_cast
__all__ += ['compare_supporting_cast']

from .sample_voucher import (
    build_sample_vouchers,
    build_shift_sample_vouchers,
    ShiftSampleVoucher,
)

__all__ += [
    'build_sample_vouchers',
    'build_shift_sample_vouchers',
    'ShiftSampleVoucher',
]


def __getattr__(name):
    if name.startswith('__'):
        raise AttributeError(name)
    # 真实子模块（algorithm/contracts/...）优先。
    import importlib
    from importlib.machinery import PathFinder
    try:
        spec = PathFinder.find_spec(f'{__name__}.{name}', __path__)
    except Exception:  # noqa: BLE001
        spec = None
    if spec is not None:
        module = importlib.import_module(f'{__name__}.{name}')
        globals()[name] = module
        return module
    from . import sample_voucher as _sv
    if name in vars(_sv):
        return vars(_sv)[name]
    if name[:1].isupper():
        return _sv.ShiftSampleVoucher
    return _sv.build_sample_vouchers
