"""Local OpenAI settings; API secrets are protected by Windows DPAPI."""
import base64
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import tempfile

PATH = Path(__file__).resolve().parents[1] / 'runs/settings/gpt.json'


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def _protect(raw, decrypt=False):
    if os.name != 'nt':
        raise ValueError('本机安全保存只支持 Windows，请使用环境变量配置。')
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    library = ctypes.WinDLL('crypt32', use_last_error=True)
    fn = library.CryptUnprotectData if decrypt else library.CryptProtectData
    fn.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                   ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    fn.restype = wintypes.BOOL
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ValueError('本机凭据加密或读取失败，请重新填写连接设置。')
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        kernel.LocalFree(target.data)


def _load():
    if not PATH.exists():
        return {}
    try:
        data = json.loads(PATH.read_text('utf-8'))
        if not isinstance(data, dict):
            raise ValueError()
        return data
    except (OSError, ValueError):
        raise ValueError('连接设置文件无法读取，请重新保存设置。') from None


def credentials():
    data = _load()
    key = os.getenv('OPENAI_API_KEY', '')
    if data.get('protected_key'):
        try:
            key = _protect(base64.b64decode(data['protected_key'], validate=True), True).decode('utf-8')
        except (ValueError, UnicodeError):
            raise ValueError('保存的凭据无法在当前 Windows 用户下读取，请重新填写。') from None
    return key, data.get('model') or os.getenv('OPENAI_MODEL', '')


def configuration():
    provider=selected_provider()
    if provider=='codex':
        from tools.codex_bridge import status
        state=status()
        data=_load()
        return {'configured':state['signedIn'],'keyConfigured':False,'model':data.get('model',''),
                'provider':'codex','message':state['message'],'available':state['available']}
    try:
        key, model = credentials()
    except ValueError as exc:
        return {'configured':False,'keyConfigured':False,'model':'','provider':'api','error':str(exc)}
    return {'configured': bool(key and model), 'keyConfigured': bool(key), 'model': model,
            'provider': 'api', 'secretStorage': 'Windows DPAPI',
            'endpoint': 'https://api.openai.com/v1/responses'}


def selected_provider():
    try:
        data=_load()
        if data.get('provider') in ('codex','api'):return data['provider']
        key,model=credentials()
        return 'api' if key and model else 'codex'
    except ValueError:return 'api'


def selected_model():
    return _load().get('model','')


def save(args):
    provider=args.get('provider','api')
    if provider not in ('codex','api'):raise ValueError('连接方式无效。')
    model = args.get('model', '')
    if not isinstance(model, str):raise ValueError('模型名称必须是文本。')
    model=model.strip()
    if not (provider=='codex' and not model) and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}', model):
        raise ValueError('请填写账户可用的 OpenAI 模型名称。')
    key = args.get('apiKey', '')
    if not isinstance(key, str) or len(key) > 1000 or '\n' in key or '\r' in key:
        raise ValueError('API Key 格式无效。')
    try:data = _load()
    except ValueError:data = {}
    if key.strip() and provider=='api':
        if len(key.strip()) < 16:
            raise ValueError('API Key 长度不足，请核对完整凭据。')
        data['protected_key'] = base64.b64encode(_protect(key.strip().encode('utf-8'))).decode('ascii')
    if args.get('clearKey') is True:
        data.pop('protected_key', None)
    data.update(model=model, provider=provider, version=2)
    PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile('w', dir=PATH.parent, encoding='utf-8', delete=False) as stream:
        json.dump(data, stream)
    Path(stream.name).replace(PATH)
    return configuration()
