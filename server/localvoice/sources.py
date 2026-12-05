"""localvoice sources -- every file the PC voice may download, pinned.

Nothing here is fetched unless the person presses a button that names the
size first (plan D5/D7). Every download is checked against the SHA-256 its
publisher states, so a changed or damaged file is refused, never used.

Where each pin was read (2026-09-30, OPUS-4 localvoice-build attempt 2):
- The Python runtime: python.org's own install-manager index
  (https://www.python.org/ftp/python/index-windows.json, id
  ``pythoncore-3.12-64``): url and sha256; size from the server's
  Content-Length. It is the same zip ``pymanager install 3.12`` extracts.
- The packages: PyPI JSON for each exact version, the cp312 win_amd64 wheel
  (or the pure-Python one); size and sha256 from PyPI. The set is the whole
  dependency closure of kokoro-onnx 0.6.1 measured in the engine attempt 1
  installed on this PC (``pip show`` of each), so ``--no-deps`` is safe.
- The model files: the kokoro-onnx GitHub release ``model-files-v1.1``; size
  and sha256 from the GitHub release API's ``digest`` field, and equal to the
  files measured on this PC.

Licences are named in the guide before any download button (plan D10):
the voice model is Apache-2.0; phonemizer and espeak-ng (loaded through
espeakng-loader) are GPL-3.0 and live only in the engine's own folder,
never in HyperRelay itself.
"""

RUNTIME = {
    "label": "Python 3.12 runtime (for the voice engine only)",
    "version": "3.12.10",
    "url": "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.zip",
    "sha256": "8649692de846c56a7189d6dae5c322ab20deb1b5908b6f39426b62a36f39415d",
    "size": 32399361,
    "licence": "PSF-2.0",
}

# (name, version, wheel bytes, sha256) -- the closure of kokoro-onnx 0.6.1.
PACKAGES = (
    ("kokoro-onnx", "0.6.1", 26084, "50c8de4950d601df41428ee5462a48c8a78bef441bf671f2492e070ef44d8a32"),
    ("onnxruntime", "1.30.0", 14311470, "f3501472571f1b1eee50e017851e7929f5ea37312d2d8c2494a19e8fc58b4a38"),
    ("phonemizer", "3.4.0", 108529, "5ff1215d0efa3606dd1b92449f6d71b5c1741efcc84c6d40c17bfaf64f6ded5f"),
    ("espeakng-loader", "0.2.4", 9437292, "41f1e08ac9deda2efd1ea9de0b81dab9f5ae3c4b24284f76533d0a7b1dd7abd7"),
    ("numpy", "2.5.3", 12567828, "0a59a421a32580a009e8a1751345bf829631b990dc1794b80514ab722b435def"),
    ("cloudpickle", "3.1.2", 22228, "9acb47f6afd73f60dc1df93bb801b472f05ff42fa6c84167d25cb206be1fbf4a"),
    ("joblib", "1.6.0", 306115, "3dbbf9f6e4b592a2357b854608e980fe6390d131d7a82f011a377ef2ebef7aba"),
    ("dlinfo", "2.0.0", 3654, "b32cc18e3ea67c0ca9ca409e5b41eed863bd1363dbc9dd3de90fedf11b61e7bc"),
    ("attrs", "26.1.0", 67548, "c647aa4a12dfbad9333ca4e71fe62ddc36f4e63b2d260a37a8b83d2f043ac309"),
    ("flatbuffers", "25.12.19", 26661, "7634f50c427838bb021c2d66a3d1168e9d199b0607e6329399f04846d42e20b4"),
    ("protobuf", "7.36.2", 456514, "a300819d441e078a5608c0d3c709796bb548136058fda017ae51d425b44fd353"),
    ("packaging", "26.3", 129956, "d7193f7c8e4e93f444fde0262bf90af30e16fa0ad0ad44cb553c87339b23cd1c"),
    ("typing_extensions", "4.16.0", 45571, "481caa481374e813c1b176ada14e97f1f67a4539ce9cfeb3f350d78d6370c2e8"),
)

_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/"

# The FULL model is the default: on this PC's CPU it gave the first audio in
# 1.34 s against 10-20x slower for int8 (attempt 1's D6 measurement).
MODEL_FILES = (
    {"name": "kokoro-v1.0.onnx", "url": _RELEASE + "kokoro-v1.0.onnx", "size": 325505369,
     "sha256": "beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a"},
    {"name": "voices-v1.0.bin", "url": _RELEASE + "voices-v1.0.bin", "size": 28214398,
     "sha256": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"},
)

# Measured on this PC after the attempt-1 install (du -sh): runtime 129M,
# engine packages 146M. Used only to tell the person the space it takes.
ENGINE_DISK_BYTES = (129 + 146) * 1024 * 1024

LICENCES = (
    {"what": "The Kokoro voice model", "licence": "Apache-2.0"},
    {"what": "phonemizer (turns words into sounds)", "licence": "GPL-3.0"},
    {"what": "espeak-ng (loaded by espeakng-loader)", "licence": "GPL-3.0"},
)


def engine_download_bytes():
    """The runtime zip plus every wheel: what "Install" fetches."""
    return RUNTIME["size"] + sum(size for _n, _v, size, _h in PACKAGES)


def model_download_bytes():
    return sum(item["size"] for item in MODEL_FILES)


def requirements_text():
    """A hash-pinned requirements file: pip refuses any wheel that differs."""
    lines = ["%s==%s --hash=sha256:%s" % (name, version, digest)
             for name, version, _size, digest in PACKAGES]
    return "\n".join(lines) + "\n"
