import json

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.gitlab import gitlab_token
from app import gitlab_credentials
from app.gitlab_credentials import KEY_FILE_ENV, TOKEN_SETTINGS, encrypt_token_map


def test_encrypted_tokens_require_the_correct_key_and_configuration_slot(monkeypatch, tmp_path):
    read, write = TOKEN_SETTINGS
    url = "https://gitlab.example.com"
    raw = json.dumps({url: "synthetic-read-token"})
    key = Fernet.generate_key()
    cipher = Fernet(key)
    encrypted = encrypt_token_map(read, raw, cipher)
    monkeypatch.setenv(read, encrypted)
    monkeypatch.delenv(KEY_FILE_ENV, raising=False)
    with pytest.raises(HTTPException, match="密钥未配置"):
        gitlab_token(read, url)

    key_path = tmp_path / "gitlab.key"
    monkeypatch.setenv(KEY_FILE_ENV, str(key_path))
    key_path.write_bytes(Fernet.generate_key())
    with pytest.raises(HTTPException, match="解密失败"):
        gitlab_token(read, url)

    key_path.write_bytes(key)
    assert gitlab_token(read, url) == "synthetic-read-token"
    monkeypatch.setenv(write, encrypted)
    with pytest.raises(HTTPException, match="配置项不匹配"):
        gitlab_token(write, url)
    monkeypatch.setenv(read, raw)
    with pytest.raises(HTTPException, match="配置密文"):
        gitlab_token(read, url)


def test_embedded_key_loads_ciphertext_without_a_key_file(monkeypatch):
    read, _ = TOKEN_SETTINGS
    url = "https://gitlab.example.com"
    key = Fernet.generate_key()
    raw = json.dumps({url: "synthetic-embedded-token"})
    monkeypatch.delenv(KEY_FILE_ENV, raising=False)
    monkeypatch.setattr(gitlab_credentials, "EMBEDDED_KEY", key)
    monkeypatch.setenv(read, encrypt_token_map(read, raw, Fernet(key)))
    assert gitlab_token(read, url) == "synthetic-embedded-token"
    monkeypatch.setenv(read, raw)
    with pytest.raises(HTTPException, match="配置密文"):
        gitlab_token(read, url)
