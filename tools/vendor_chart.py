"""Reproduce the two self-hosted chart assets from the pinned MIT-licensed npm distribution."""

import base64
import hashlib
import io
import tarfile
from pathlib import Path
from urllib.request import urlopen

VERSION = "4.6.3"
SHA512 = "KbF9XJ3USE/eqhh5yNJh5fNIu/yDtVabYaNk2SueG86wpmN4XPAp+EAiOsTMQWdvnhUEDfvqd3RJuM37cWEKXg=="
DEST = Path(__file__).resolve().parents[1] / "onboarding" / "static" / "vendor"


def main() -> None:
    with urlopen(f"https://registry.npmjs.org/chart.js/-/chart.js-{VERSION}.tgz", timeout=30) as resp:
        package = resp.read()
    if base64.b64encode(hashlib.sha512(package).digest()).decode() != SHA512:
        raise ValueError("Chart.js integrity verification failed.")
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as archive:
        DEST.mkdir(exist_ok=True)
        for source, name in (("dist/chart.umd.min.js", "chart.umd.min.js"), ("LICENSE.md", "Chart.js-LICENSE.md")):
            handle = archive.extractfile("package/" + source)
            if handle is None:
                raise ValueError(f"Missing regular file: {source}")
            (DEST / name).write_bytes(handle.read())
    print(f"Vendored verified Chart.js {VERSION} and its license.")


if __name__ == "__main__":
    main()
