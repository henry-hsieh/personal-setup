"""Tests for AFT's offline asset precache."""

import base64
import hashlib
import importlib.util
import io
import json
import os
import sys
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "packages/opencode/scripts/precache-aft.py"
STORAGE_INIT = REPO / "src/settings/.local/share/scripts/aft-storage-init.sh"
# The login script uses this base; tests create their own private directory under it.
SHM_ROOT = Path("/dev/shm")  # noqa: S108
SPEC = importlib.util.spec_from_file_location("precache_aft", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Unable to load AFT precache script")
aft = importlib.util.module_from_spec(SPEC)
previous_bytecode_setting = sys.dont_write_bytecode
sys.dont_write_bytecode = True
SPEC.loader.exec_module(aft)
sys.dont_write_bytecode = previous_bytecode_setting

LIB = b"main library"
PROVIDERS = b"providers library"
PIN = hashlib.sha256(LIB).hexdigest()
REVISION = "a" * 40
AFT_VERSION = "0.74.0"
MANIFEST_URL = aft.AFT_MANIFEST_URL % AFT_VERSION
WASM = b"fixture grammar"
WASM_HASH = hashlib.sha256(WASM).hexdigest()
GRAMMAR_URL = f"{aft.AFT_RELEASE_URL}grammars-1/{WASM_HASH}.wasm"
GRAMMAR = {
    "language": "systemverilog",
    "sha256": WASM_HASH,
    "size": len(WASM),
    "url": GRAMMAR_URL,
}
MANIFEST = json.dumps(
    {"grammars": [{"language": "luau"}, GRAMMAR, {"language": "hlsl"}]}
)
BRIDGE = (
    """const ORT_VERSION = "1.24.4";
const ORT_PLATFORM_MAP = { darwin: { arm64: { librarySha256: "other" } },
 linux: { x64: { assetName: `onnxruntime-linux-x64-${ORT_VERSION}`,
 librarySha256: "%s",
 }, arm64: { librarySha256: "different" } } };"""
    % PIN
)


def package_bytes(include_provider=True):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("runtimes/linux-x64/native/libonnxruntime.so", LIB)
        if include_provider:
            archive.writestr(
                "runtimes/linux-x64/native/libonnxruntime_providers_shared.so",
                PROVIDERS,
            )
    return data.getvalue()


class PrecacheAftTests(unittest.TestCase):
    def test_github_primary_and_checksum_failure(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            for name, content in [
                ("libonnxruntime.so.1.24.4", LIB),
                ("libonnxruntime_providers_shared.so", PROVIDERS),
            ]:
                info = tarfile.TarInfo("onnxruntime-linux-x64-1.24.4/lib/" + name)
                info.size = len(content)
                archive.addfile(info, io.BytesIO(content))
        data = stream.getvalue()
        with patch.object(aft, "fetch", return_value=data) as fetch:
            self.assertEqual(
                aft.download_ort("1.24.4", PIN),
                (LIB, PROVIDERS, hashlib.sha256(data).hexdigest()),
            )
            self.assertEqual(fetch.call_count, 1)
            self.assertIn(
                "github.com/microsoft/onnxruntime/releases", fetch.call_args.args[0]
            )
        with (
            patch.object(aft, "fetch", return_value=data) as fetch,
            self.assertRaisesRegex(RuntimeError, "bridge pin"),
        ):
            aft.download_ort("1.24.4", "0" * 64)
        self.assertEqual(fetch.call_count, 1)

    def test_bridge_pin_selection_and_upgrade(self):
        self.assertEqual(aft.bridge_runtime(BRIDGE), ("1.24.4", PIN))
        self.assertEqual(
            aft.bridge_runtime(BRIDGE.replace("1.24.4", "1.25.0")), ("1.25.0", PIN)
        )
        for source in ("", BRIDGE.replace(PIN, "bad"), BRIDGE + BRIDGE):
            with self.subTest(source=source), self.assertRaises(RuntimeError):
                aft.bridge_runtime(source)

    def test_nuget_download_and_pin(self):
        data = package_bytes()
        checksum = base64.b64encode(hashlib.sha512(data).digest())
        registration = json.dumps(
            {"catalogEntry": "https://api.nuget.org/v3/catalog0/data/test"}
        ).encode()
        catalog = json.dumps(
            {"packageHashAlgorithm": "SHA512", "packageHash": checksum.decode()}
        ).encode()
        with patch.object(
            aft,
            "fetch",
            side_effect=[OSError("GitHub unavailable"), data, registration, catalog],
        ) as fetch:
            lib, providers, digest = aft.download_ort("1.24.4", PIN)
        self.assertEqual(
            (lib, providers, digest), (LIB, PROVIDERS, hashlib.sha256(data).hexdigest())
        )
        self.assertEqual(
            fetch.call_args_list[1].args[0],
            "https://api.nuget.org/v3-flatcontainer/microsoft.ml.onnxruntime/1.24.4/microsoft.ml.onnxruntime.1.24.4.nupkg",
        )

    def test_fail_closed_for_corruption_wrong_pin_and_missing_file(self):
        data = package_bytes()
        checksum = base64.b64encode(hashlib.sha512(data).digest())
        registration = json.dumps(
            {"catalogEntry": "https://api.nuget.org/v3/catalog0/data/test"}
        ).encode()
        catalog = json.dumps(
            {"packageHashAlgorithm": "SHA512", "packageHash": checksum.decode()}
        ).encode()
        with (
            patch.object(
                aft,
                "fetch",
                side_effect=[
                    OSError("GitHub unavailable"),
                    data,
                    registration,
                    catalog.replace(checksum, b"bad"),
                ],
            ),
            self.assertRaisesRegex(RuntimeError, "package checksum"),
        ):
            aft.download_ort("1.24.4", PIN)
        with (
            patch.object(
                aft,
                "fetch",
                side_effect=[
                    OSError("GitHub unavailable"),
                    data,
                    registration,
                    catalog,
                ],
            ),
            self.assertRaisesRegex(RuntimeError, "bridge pin"),
        ):
            aft.download_ort("1.24.4", "0" * 64)
        data = package_bytes(include_provider=False)
        checksum = base64.b64encode(hashlib.sha512(data).digest())
        catalog = json.dumps(
            {"packageHashAlgorithm": "SHA512", "packageHash": checksum.decode()}
        ).encode()
        with (
            patch.object(
                aft,
                "fetch",
                side_effect=[
                    OSError("GitHub unavailable"),
                    data,
                    registration,
                    catalog,
                ],
            ),
            self.assertRaises(KeyError),
        ):
            aft.download_ort("1.24.4", PIN)

    def test_cache_layout_and_invalid_existing_cache_repaired(self):
        data = package_bytes()
        checksum = base64.b64encode(hashlib.sha512(data).digest())

        def fetch(url):
            if url == MANIFEST_URL:
                return MANIFEST.encode()
            if url == GRAMMAR_URL:
                return WASM
            if "github.com" in url:
                raise OSError("GitHub unavailable")
            if url.endswith(".nupkg"):
                return data
            if "/registration5-semver1/" in url:
                return json.dumps(
                    {"catalogEntry": "https://api.nuget.org/v3/catalog0/data/test"}
                ).encode()
            if "/catalog0/data/" in url:
                return json.dumps(
                    {"packageHashAlgorithm": "SHA512", "packageHash": checksum.decode()}
                ).encode()
            if "/api/models/" in url:
                return json.dumps([] if "/tree/" in url else {"sha": REVISION}).encode()
            return b"model"

        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, {"HOME": home}),
            patch.object(aft, "fetch", side_effect=fetch),
        ):
            aft.main("1.24.4", PIN, AFT_VERSION)
            root = Path(home) / ".local/share/cortexkit/aft/onnxruntime/1.24.4"
            self.assertEqual(
                (root.parent.parent / "grammars" / f"{WASM_HASH}.wasm").read_bytes(),
                WASM,
            )
            self.assertEqual((root / "libonnxruntime.so").read_bytes(), LIB)
            self.assertEqual(
                (root / "libonnxruntime_providers_shared.so").read_bytes(), PROVIDERS
            )
            marker = json.loads((root / ".aft-onnx-installed").read_text())
            self.assertEqual(marker["sha256"], PIN)
            self.assertEqual(marker["archiveSha256"], hashlib.sha256(data).hexdigest())
            with patch.object(aft, "fetch", return_value=MANIFEST.encode()) as network:
                aft.main("1.24.4", PIN, AFT_VERSION)
                network.assert_called_once_with(MANIFEST_URL)
            (root / "libonnxruntime.so.1.24.4").write_bytes(b"wrong")
            aft.main("1.24.4", PIN, AFT_VERSION)
            self.assertEqual((root / "libonnxruntime.so").read_bytes(), LIB)

            for link in ("libonnxruntime.so", "libonnxruntime.so.1"):
                with self.subTest(link=link):
                    (root / link).unlink()
                    (root / link).symlink_to("libonnxruntime_providers_shared.so")
                    aft.main("1.24.4", PIN, AFT_VERSION)
                    self.assertEqual(
                        (root / link).resolve(),
                        (root / "libonnxruntime.so.1.24.4").resolve(),
                    )

            for marker in (
                None,
                [],
                "text",
                42,
                True,
                {},
                {"sha256": PIN, "version": "wrong"},
            ):
                with self.subTest(marker=marker):
                    (root / ".aft-onnx-installed").write_text(json.dumps(marker))
                    aft.main("1.24.4", PIN, AFT_VERSION)
                    self.assertEqual(
                        json.loads((root / ".aft-onnx-installed").read_text())[
                            "sha256"
                        ],
                        PIN,
                    )

            # Exercise the CLI with a complete cache and only the manifest available.
            bridge = Path(home) / "onnx-runtime.js"
            bridge.write_text(BRIDGE)
            result = subprocess.run(  # noqa: S603
                [
                    sys.executable,
                    "-B",
                    "-c",
                    "import io,runpy,socket,sys,urllib.request; "
                    "socket.create_connection=lambda *a,**k: sys.exit('unexpected network'); "
                    "url,manifest=sys.argv[1:3]; "
                    "urllib.request.urlopen=lambda req,**kw: io.BytesIO(manifest.encode()) "
                    "if req.full_url==url else sys.exit('unexpected URL: '+req.full_url); "
                    "sys.argv=sys.argv[3:]; runpy.run_path(sys.argv[0],run_name='__main__')",
                    MANIFEST_URL,
                    MANIFEST,
                    str(SCRIPT),
                    str(bridge),
                    AFT_VERSION,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_grammar_cache_repairs_corruption_and_refuses_invalid_downloads(self):
        with tempfile.TemporaryDirectory() as storage:
            cache = Path(storage) / "grammars"
            cache.mkdir()
            path = cache / f"{WASM_HASH}.wasm"
            corrupt = b"x" * len(WASM)
            path.write_bytes(corrupt)

            for invalid in (WASM[:-1], corrupt):
                with (
                    self.subTest(invalid=invalid),
                    patch.object(aft, "fetch", side_effect=[MANIFEST, invalid]),
                    self.assertRaisesRegex(
                        RuntimeError, "does not match the release manifest"
                    ),
                ):
                    aft.precache_systemverilog(storage, AFT_VERSION)
                self.assertEqual(path.read_bytes(), corrupt)

            with patch.object(aft, "fetch", side_effect=[MANIFEST, WASM]) as network:
                aft.precache_systemverilog(storage, AFT_VERSION)
            self.assertEqual(
                [call.args[0] for call in network.call_args_list],
                [MANIFEST_URL, GRAMMAR_URL],
            )
            self.assertEqual(path.read_bytes(), WASM)
            pin = cache / "systemverilog.sha256"
            self.assertEqual(pin.read_text(), f"{WASM_HASH}\n")
            self.assertEqual(set(cache.iterdir()), {path, pin})

    @unittest.skipUnless(os.access(SHM_ROOT, os.W_OK), "requires writable /dev/shm")
    def test_login_reuses_verified_copy_and_repairs_corrupt_copy(self):
        with (
            tempfile.TemporaryDirectory() as home,
            tempfile.TemporaryDirectory(dir=SHM_ROOT, prefix="aft-test-") as fast,
        ):
            storage = Path(home) / ".local/share/cortexkit/aft"
            with patch.object(aft, "fetch", side_effect=[MANIFEST, WASM]):
                aft.precache_systemverilog(storage, AFT_VERSION)

            root = Path(fast) / "aft-storage"
            root.mkdir(mode=0o700)
            persistent = storage / "grammars"
            cache = root / "grammars"
            cache.symlink_to(persistent)

            def login():
                result = subprocess.run(  # noqa: S603
                    ["/bin/bash", str(STORAGE_INIT)],
                    env={**os.environ, "HOME": home, "USER": Path(fast).name},
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(result.stdout.strip(), str(root))
                return result.stderr

            self.assertEqual(login(), "")
            self.assertFalse(cache.is_symlink())
            path = cache / f"{WASM_HASH}.wasm"
            self.assertEqual(path.read_bytes(), WASM)
            self.assertEqual(set(cache.iterdir()), {path})
            inode = path.stat().st_ino
            self.assertEqual(login(), "")
            self.assertEqual(path.stat().st_ino, inode)

            other_path = cache / "other.wasm"
            other_path.write_bytes(b"another grammar")
            corrupt = b"x" * len(WASM)
            path.write_bytes(corrupt)
            self.assertEqual(login(), "")
            self.assertEqual(path.read_bytes(), WASM)
            self.assertEqual(other_path.read_bytes(), b"another grammar")

            path.write_bytes(corrupt)
            (persistent / path.name).write_bytes(b"corrupt source")
            self.assertIn("Could not seed the SystemVerilog grammar cache", login())
            self.assertEqual(path.read_bytes(), corrupt)
            self.assertEqual(set(cache.iterdir()), {path, other_path})

    def test_incomplete_model_cache_is_repaired(self):
        def fetch(url):
            if "/api/models/" in url:
                return json.dumps([] if "/tree/" in url else {"sha": REVISION}).encode()
            return b"model"

        with (
            tempfile.TemporaryDirectory() as storage,
            patch.object(aft, "fetch", side_effect=fetch) as network,
        ):
            aft.precache_model(storage)
            root = (
                Path(storage) / "semantic/models/models--Qdrant--all-MiniLM-L6-v2-onnx"
            )
            snapshot = root / "snapshots" / REVISION
            with patch.object(
                aft, "fetch", side_effect=AssertionError("unexpected network")
            ):
                aft.precache_model(storage)
            for name in aft.FILES:
                with self.subTest(name=name):
                    # A dangling snapshot link must not count as a cached file.
                    (snapshot / name).resolve().unlink()
                    network.reset_mock()
                    aft.precache_model(storage)
                    self.assertTrue(network.called)
                    self.assertTrue((snapshot / name).is_file())
            for revision in ("", "../../outside"):
                with self.subTest(revision=revision):
                    (root / "refs/main").write_text(revision)
                    aft.precache_model(storage)
                    self.assertEqual((root / "refs/main").read_text(), REVISION)
            (root / "refs/main").write_bytes(b"\xff\xfe")
            network.reset_mock()
            aft.precache_model(storage)
            self.assertTrue(network.called)
            self.assertEqual((root / "refs/main").read_text(), REVISION)


if __name__ == "__main__":
    unittest.main()
