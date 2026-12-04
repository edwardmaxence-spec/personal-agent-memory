"""Check local preparation without sending any API request."""
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / '.env', override=False)
sys.path.insert(0, str(ROOT))

import run

data, _ = run.load_dataset('logiqa', 20)
profiles = run.load_user_profiles()
print(f'Python: {sys.version.split()[0]}')
print(f'LogiQA cached questions: {len(data)}; user profiles: {len(profiles)}')
print('DEEPSEEK_API_KEY: ' + ('configured (hidden)' if os.getenv('DEEPSEEK_API_KEY') else 'not configured'))
print('DEEPSEEK_MODEL: ' + (os.getenv('DEEPSEEK_MODEL') or 'not configured; exact API identifier still needs validation'))
print('No API request sent.')
