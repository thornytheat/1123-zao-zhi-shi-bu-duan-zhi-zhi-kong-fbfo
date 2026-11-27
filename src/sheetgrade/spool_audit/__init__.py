"""班组对账。"""
from .service import evaluate

__all__ = ["evaluate"]
from .service import audit_grade_backtest
__all__ += ['audit_grade_backtest']


def build_sample_vouchers(*args, **options):
    """把结单标签签发为下一班训练/验收样本凭证（转发到断纸拟合工作台）。"""
    from ..breakpoint_model.sample_voucher import build_sample_vouchers as _build
    return _build(*args, **options)


def __getattr__(name):
    if name.startswith('__'):
        raise AttributeError(name)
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
    from ..breakpoint_model import sample_voucher as _sv
    if name in vars(_sv):
        return vars(_sv)[name]
    if name[:1].isupper():
        return _sv.ShiftSampleVoucher
    return _sv.build_sample_vouchers
