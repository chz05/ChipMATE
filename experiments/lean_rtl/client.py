"""Small local vLLM client. Credentials never enter manifests or prompts."""
import json
import os
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

MODEL = 'Goedel-Prover-V3'
URL = 'http://127.0.0.1:' + str(int(os.environ.get('VLLM_PORT','8173'))) + '/v1'
OPENER = build_opener(ProxyHandler({}))


def request(path, payload=None):
    key = Path(os.environ['VLLM_KEY_FILE']).read_text().strip()
    if not key:
        raise RuntimeError('Empty API key')
    body = json.dumps(payload).encode() if payload is not None else None
    req = Request(URL + path, data=body, headers={
        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    with OPENER.open(req, timeout=1200 if body else 10) as result:
        return json.load(result)


def declared_dtype(config):
    # Goedel V3 declares its language model's dtype inside text_config.
    for scope in (config, config.get('text_config') or {}):
        dtype = scope.get('dtype') or scope.get('torch_dtype')
        if dtype:
            return dtype
    return None


def verify_service(precision, *, model=MODEL):
    root = Path(os.environ['MODEL_ROOT']).resolve()
    expected = model + ('-FP8' if precision == 'fp8' else '')
    if root.name != expected:
        raise RuntimeError('Checkpoint directory and precision disagree')
    config = json.loads((root/'config.json').read_text())
    if precision == 'bf16' and declared_dtype(config) != 'bfloat16':
        raise RuntimeError('Expected a BF16 checkpoint')
    quant = (config.get('quantization_config') or {}).get('quant_method')
    if quant != ('fp8' if precision == 'fp8' else None):
        raise RuntimeError('Wrong quantization setting')
    entries = request('/models')['data']
    if not any(m['id']==model and m['root']==str(root) for m in entries):
        raise RuntimeError('Wrong vLLM endpoint or model directory')


def generate(messages, *, model=MODEL, **settings):
    return request('/chat/completions', dict(model=model, messages=messages, **settings))
