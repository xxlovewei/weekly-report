"""GitLab 配置的加密与读取。"""

import argparse
from getpass import getpass
import json
import os
from pathlib import Path
import sys

from cryptography.fernet import Fernet, InvalidToken

KEY_FILE_ENV = "DEPLOYMENT_GITLAB_TOKEN_KEY_FILE"
ENCRYPTED_PREFIX = "fernet:"
TOKEN_SETTINGS = ("DEPLOYMENT_GITLAB_TOKENS", "DEPLOYMENT_GITLAB_WRITE_TOKENS")
# 构建环境专用镜像时注入密钥。共享源码保留空值。
EMBEDDED_KEY = None


class CredentialError(ValueError):
    """凭据错误仅描述类别，避免把密文或原令牌带入日志。"""


def parse_token_map(value):
    try:
        tokens = json.loads(value)
    except (ValueError, UnicodeError):
        raise CredentialError("GitLab 凭据配置不是有效的 JSON") from None
    if not isinstance(tokens, dict) or any(not isinstance(token, str) or not token.strip() for token in tokens.values()):
        raise CredentialError("GitLab 凭据必须是键到令牌的 JSON 对象")
    return tokens


def encrypt_token_map(setting, value, cipher):
    # 将配置项名称绑定到密文，避免只读和写入凭据被互换。
    payload = json.dumps({"setting": setting, "tokens": parse_token_map(value)}).encode()
    return ENCRYPTED_PREFIX + cipher.encrypt(payload).decode("ascii")


def load_token_map(setting):
    raw = os.getenv(setting, "")
    if not raw:
        return {}
    key_file = os.getenv(KEY_FILE_ENV)
    if not raw.startswith(ENCRYPTED_PREFIX):
        if EMBEDDED_KEY or key_file:
            raise CredentialError("GitLab 凭据已启用加密模式，请配置密文")
        return parse_token_map(raw)
    if not EMBEDDED_KEY and not key_file:
        raise CredentialError("GitLab 凭据解密密钥未配置")
    try:
        cipher = Fernet(EMBEDDED_KEY or Path(key_file).read_bytes().strip())
        payload = json.loads(cipher.decrypt(raw.removeprefix(ENCRYPTED_PREFIX)))
    except (InvalidToken, OSError, ValueError, UnicodeError):
        raise CredentialError("GitLab 凭据解密失败，请核对密钥和配置") from None
    if not isinstance(payload, dict) or payload.get("setting") != setting or not isinstance(payload.get("tokens"), dict):
        raise CredentialError("GitLab 凭据与配置项不匹配")
    return payload["tokens"]


def main():
    parser = argparse.ArgumentParser(description="在部署主机生成 GitLab 令牌密文")
    parser.add_argument("setting", choices=TOKEN_SETTINGS)
    parser.add_argument("key_file", type=Path)
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.exit(1, "请输入隐藏凭据的交互式终端。\n")
    try:
        value = getpass("GitLab 令牌 JSON（输入隐藏）: ")
        print(encrypt_token_map(args.setting, value, Fernet(args.key_file.read_bytes().strip())))
    except (OSError, ValueError, EOFError):
        parser.exit(1, "生成密文失败，请检查密钥文件和 JSON 格式。\n")


if __name__ == "__main__":
    main()
