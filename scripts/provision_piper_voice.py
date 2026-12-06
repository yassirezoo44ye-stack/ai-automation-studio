"""Fetch and verify an operator-selected Piper voice during the Docker build."""
import hashlib
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import urlopen


def install_asset(url: str, checksum: str, destination: Path, max_bytes: int) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Voice assets require a public HTTPS URL")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
        raise ValueError("Voice assets require a SHA-256 checksum")
    digest = hashlib.sha256()
    with NamedTemporaryFile(dir=destination.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            with urlopen(url, timeout=45) as response:
                if urlsplit(response.geturl()).scheme != "https":
                    raise ValueError("Voice asset redirected away from HTTPS")
                remaining = max_bytes
                while chunk := response.read(1024 * 1024):
                    remaining -= len(chunk)
                    if remaining < 0:
                        raise ValueError("Voice asset exceeds its size limit")
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != checksum.lower():
                raise ValueError("Voice asset checksum mismatch")
            output.flush()
            temporary.chmod(0o644)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def main() -> None:
    root = Path("/opt/flow-piper")
    root.mkdir(parents=True, exist_ok=True)
    model_url = os.environ["FLOW_PIPER_MODEL_URL"]
    config_url = os.environ["FLOW_PIPER_CONFIG_URL"]
    install_asset(config_url, os.environ["FLOW_PIPER_CONFIG_SHA256"], root / "voice.onnx.json", 1024**2)
    install_asset(model_url, os.environ["FLOW_PIPER_MODEL_SHA256"], root / "voice.onnx", 128 * 1024**2)


if __name__ == "__main__":
    main()
