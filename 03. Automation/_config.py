import os
import sys
from pathlib import Path

'''
[Purpose]
Central configuration for the pipeline. Secrets are NOT stored in this file: every
API key, account ID and contact header is read from environment variables.

[Where the values come from]
- Local machine: a `.env` file in the repo root (copy `.env.example` to `.env` and
  fill it in). `.env` is gitignored and never committed.
- Cloud / CI:    environment variables or the host's secret store (e.g. GitHub
  Actions secrets) with the same names.

[Key lists]
Services that support key rotation take a comma-separated list, e.g.
    BLS_API_KEYS=key_one,key_two
The variable names below (bls_api_keys, fred_api_keys, ...) are unchanged, so every
script that does `from _config import *` keeps working without edits.
'''

#######################################################################################
#ENVIRONMENT - LOAD .env (OPTIONAL)
#######################################################################################

REPO_ROOT = Path(__file__).resolve().parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(REPO_ROOT / '.env')
except ImportError:
    # python-dotenv not installed: fall back to variables already in the environment
    pass


def _env_list(name: str, default: list[str] | None = None, required: bool = False) -> list[str]:
    '''
    [Function]
    Reads a comma-separated environment variable into a list of keys.

    [Parameters]
    - name: Environment variable name
    - default: Value used when the variable is missing or empty
    - required: Print a warning when a real credential is missing, so a failed
      run says which variable to set instead of failing later with a quota error
    '''
    raw = os.environ.get(name, '')
    keys = [k.strip() for k in raw.split(',') if k.strip()]

    if keys:
        return keys

    if required:
        print(
            f'[_config] WARNING: {name} is not set. Add it to .env (local) or the '
            f'host secret store (cloud). Calls to this service will fail.',
            file=sys.stderr
        )

    return list(default or [])


#######################################################################################
#IBKR - CONFIGURATION
#######################################################################################

host = os.environ.get('IBKR_HOST', '127.0.0.1')
port = int(os.environ.get('IBKR_PORT', '7497'))
client_id = int(os.environ.get('IBKR_CLIENT_ID', '1'))
ib_account = os.environ.get('IBKR_ACCOUNT', '')

#######################################################################################
#API KEY - CONFIGURATION
#######################################################################################

#API KEYS - REAL CREDENTIALS (REQUIRED FOR THE SERVICES THAT USE THEM)
bls_api_keys = _env_list('BLS_API_KEYS', required=True)
fred_api_keys = _env_list('FRED_API_KEYS', required=True)
nasdaq_api_keys = _env_list('NASDAQ_API_KEYS')
gemini_api_keys = _env_list('GEMINI_API_KEYS', required=True)
usda_api_keys = _env_list('USDA_API_KEYS')

#API KEYS - RATE-LIMIT SLOT LABELS (NOT SECRETS)
#These services need no key; the label only gives APIKeyManager a slot to count calls
yfinance_api_keys = _env_list('YFINANCE_API_KEYS', default=['yfinance_1'])
cnbc_api_keys = _env_list('CNBC_API_KEYS', default=['cnbc_1'])
boc_api_keys = _env_list('BOC_API_KEYS', default=['boc_1'])
sec_api_keys = _env_list('SEC_API_KEYS', default=['sec_1'])

#######################################################################################
#HEADERS - CONFIGURATION
#######################################################################################

#SEC requires a descriptive User-Agent with a contact email on every request
sec_user_agent = os.environ.get('SEC_USER_AGENT', '')
if not sec_user_agent:
    print(
        '[_config] WARNING: SEC_USER_AGENT is not set (format: "Name email@domain.com"). '
        'SEC EDGAR may reject requests without it.',
        file=sys.stderr
    )

sec_headers = {
    'User-Agent': sec_user_agent or 'market-research pipeline',
    'Accept': 'application/json',
    'Accept-Encoding': 'gzip, deflate',
    'Connection': 'keep-alive'
}
headers_list = [
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_4) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:125.0) Gecko/20100101 Firefox/125.0",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (iPad; CPU OS 16_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.5 Mobile/15E148 Safari/604.1",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 11.0; Win64; x64) Edg/124.0.2478.51",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_6_1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_2_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 7 Pro) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/125.0.2535.51",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (X11; Linux i686; rv:124.0) Gecko/20100101 Firefox/124.0",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_5_2) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.6 Safari/605.1.15",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-S918U) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Mobile Safari/537.36",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:122.0) Gecko/20100101 Firefox/122.0",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_1) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:119.0) Gecko/20100101 Firefox/119.0",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 11.0; Win64; x64) Edg/126.0.2592.87",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_1) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.2 Safari/605.1.15",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:126.0) Gecko/20100101 Firefox/126.0",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Linux; Android 12; Pixel 6) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Mobile Safari/537.36",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0_4) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/127.0.2639.69",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:127.0) Gecko/20100101 Firefox/127.0",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 13_4) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Windows NT 11.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0",
        "Accept": "application/json",
        "Connection": "keep-alive"
    },
    {
        "User-Agent": "Mozilla/5.0 (Linux; Android 14; SM-G998U) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Mobile Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Connection": "keep-alive"
    }
]
