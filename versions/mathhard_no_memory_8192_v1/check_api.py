"""One minimal official DeepSeek request. Never print or log credentials."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from dotenv import load_dotenv, set_key
from openai import OpenAI, APIStatusError, APIConnectionError, APITimeoutError

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env', override=False)
base = os.environ.get('DEEPSEEK_API_BASE', '').rstrip('/')
key = os.environ.get('DEEPSEEK_API_KEY', '')
if urlparse(base).hostname != 'api.deepseek.com' or urlparse(base).scheme != 'https':
    sys.exit('STOP: expected official HTTPS DeepSeek endpoint; no credential sent.')
if not key or not key.startswith('sk-'):
    sys.exit('STOP: local key missing or unexpected format; no request sent.')

try:
    client = OpenAI(api_key=key, base_url=base, timeout=30, max_retries=0)
    ids = sorted(m.id for m in client.models.list().data)
    print('Available model identifiers: ' + ', '.join(ids))
    requested = os.environ.get('DEEPSEEK_MODEL') or 'deepseek-flash'
    if requested not in ids:
        sys.exit('STOP: intended Flash identifier not listed; no generation request sent.')
    response = client.chat.completions.create(
        model=requested,
        messages=[{'role': 'user', 'content': 'Reply with exactly OK.'}],
        max_tokens=32,
        extra_body={'thinking': {'type': 'disabled'}},
    )
    report = {
        'checked_at_utc': datetime.now(timezone.utc).isoformat(),
        'endpoint': base, 'requested_model': requested,
        'reported_model': response.model, 'thinking': 'disabled',
        'finish_reason': response.choices[0].finish_reason,
        'reply': response.choices[0].message.content,
        'usage': response.usage.model_dump() if response.usage else None,
        'purpose': 'Connectivity check only; not a benchmark result',
    }
    folder = ROOT / 'outputs' / 'setup'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'api_connectivity.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    set_key(str(ROOT / '.env'), 'DEEPSEEK_MODEL', requested)
    print(json.dumps(report, ensure_ascii=False, indent=2))
except APIStatusError as error:
    print(f'API request failed: HTTP {error.status_code}. No credential or response body printed.')
    sys.exit(1)
except (APIConnectionError, APITimeoutError):
    sys.exit('API connection failed or timed out. No credential printed; no automatic retry.')
