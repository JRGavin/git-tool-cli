import configparser
import os
import getpass
import hashlib
import base64
from pathlib import Path
from cryptography.fernet import Fernet

CONFIG_FILE_NAME = "config.ini"
SALT = b"git-tool-salt-2024"  # 固定盐值

def get_encryption_key():
    """Generate encryption key based on machine username and fixed salt."""
    # 使用当前用户名 + 盐值进行哈希，生成 32 字节密钥
    username = getpass.getuser()
    key_material = hashlib.pbkdf2_hmac('sha256', username.encode(), SALT, 100000, 32)
    key = base64.urlsafe_b64encode(key_material)
    return key

def encrypt_token(token: str) -> str:
    """Encrypt access token using Fernet."""
    if not token:
        return ""
    key = get_encryption_key()
    f = Fernet(key)
    encrypted = f.encrypt(token.encode())
    return base64.urlsafe_b64encode(encrypted).decode()

def decrypt_token(encrypted_token: str) -> str:
    """Decrypt access token using Fernet."""
    if not encrypted_token:
        return ""
    try:
        key = get_encryption_key()
        f = Fernet(key)
        # 先解码 base64
        encrypted = base64.urlsafe_b64decode(encrypted_token.encode())
        decrypted = f.decrypt(encrypted)
        return decrypted.decode()
    except Exception:
        # 解密失败（可能是旧版本明文存储或机器变更），返回空字符串
        return ""

def get_config_path():
    """Determines the configuration file path.
    Prioritizes current directory, falls back to user's home directory.
    """
    # Check current directory first
    current_dir_config = Path(CONFIG_FILE_NAME)
    if current_dir_config.exists():
        return current_dir_config.resolve()

    # Fallback to user's home directory
    home_dir = Path.home()
    fallback_config_dir = home_dir / ".config" / "git-tool"
    fallback_config_path = fallback_config_dir / CONFIG_FILE_NAME

    # Ensure the fallback directory exists
    try:
        fallback_config_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        # If unable to create directory, print error and continue with current dir as best effort
        print(f"Warning: Could not create config directory {fallback_config_dir}: {e}")
        return current_dir_config.resolve() # Return current dir path as last resort

    return fallback_config_path.resolve()

def load_config(config_path: Path, initialize: bool = False):
    """
    Loads configuration from the specified path.
    If initialize is True, prompts user for missing values and saves the config.
    """
    config = configparser.ConfigParser()
    config.read(config_path)

    config_data = {}
    needs_saving = False

    # Get GitLab URL
    gitlab_url = config.get("GitLab", "gitlab_url", fallback=None)
    if gitlab_url is None or initialize:
        if initialize:
            print("\n--- GitTool Configuration ---")
            print(f"Configuration file will be saved at: {config_path}")
            gitlab_url = input("Enter GitLab URL (default: https://www.github.com): ") or "https://www.github.com"
            # Basic validation
            if not (gitlab_url.startswith("http://") or gitlab_url.startswith("https://")):
                print("Warning: GitLab URL should start with http:// or https://. Appending https://.")
                gitlab_url = "https://" + gitlab_url
            needs_saving = True
        else:
            raise ValueError("GitLab URL not found in configuration. Please run 'git-tool init'.")
    config_data["gitlab_url"] = gitlab_url

    # Get Access Token (encrypted)
    encrypted_token = config.get("GitLab", "access_token", fallback=None)
    access_token = None
    
    if encrypted_token:
        # 尝试解密
        access_token = decrypt_token(encrypted_token)
    
    if not access_token or initialize:
        if initialize:
            access_token = input("Enter GitLab Access Token: ")
            # Basic check if token looks like a token (e.g., not empty)
            if not access_token:
                raise ValueError("Access Token cannot be empty.")
            needs_saving = True
        else:
            raise ValueError("GitLab Access Token not found in configuration. Please run 'git-tool init'.")
    config_data["access_token"] = access_token

    # Save config if needed
    if needs_saving:
        # 加密 token 后保存
        encrypted_token = encrypt_token(config_data["access_token"])
        config["GitLab"] = {
            "gitlab_url": config_data["gitlab_url"],
            "access_token": encrypted_token,
        }
        try:
            with open(config_path, 'w') as configfile:
                config.write(configfile)
            print(f"Configuration saved to {config_path}")
        except IOError as e:
            raise IOError(f"Could not write configuration to {config_path}: {e}")
        print("---------------------------\n")

    return config_data

def save_config(config_data, config_path: Path):
    """Saves the configuration data to the specified path."""
    config = configparser.ConfigParser()
    # 加密 token 后保存
    encrypted_token = encrypt_token(config_data["access_token"])
    config["GitLab"] = {
        "gitlab_url": config_data["gitlab_url"],
        "access_token": encrypted_token,
    }
    try:
        with open(config_path, 'w') as configfile:
            config.write(configfile)
        print(f"Configuration updated and saved to {config_path}")
    except IOError as e:
        raise IOError(f"Could not write configuration to {config_path}: {e}")
