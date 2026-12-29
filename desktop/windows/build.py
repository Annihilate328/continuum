"""Assemble a local x64 Windows candidate from an explicitly supplied WebView2 SDK."""
import argparse
import base64
import struct
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / 'live'))
import brand_assets
import portable

SDK = '1.0.2903.40'
HASH = 'ef128016dd1e51c59178c827ed5b8aa3322c57afa8675d930f8109505542ad74'
COMPONENTS = {
    'lib/net462/Microsoft.Web.WebView2.Core.dll': 'Microsoft.Web.WebView2.Core.dll',
    'lib/net462/Microsoft.Web.WebView2.WinForms.dll': 'Microsoft.Web.WebView2.WinForms.dll',
    'runtimes/win-x64/native/WebView2Loader.dll': 'WebView2Loader.dll',
    'LICENSE.txt': 'WebView2-LICENSE.txt',
    'NOTICE.txt': 'WebView2-NOTICE.txt',
}


def assemble(sdk, output, *, probe=False):
    if '.private' in str(sdk.resolve()).lower() or sha256(sdk.read_bytes()).hexdigest() != HASH:
        raise ValueError('请核对 WebView2 SDK 的版本和摘要。')
    output.mkdir(parents=True, exist_ok=False)
    with ZipFile(BytesIO(portable.build())) as package:
        package.extractall(output)
    with ZipFile(sdk) as archive:
        for original, destination in COMPONENTS.items():
            (output / destination).write_bytes(archive.read(original))
    csc = Path(os.environ['SystemRoot']) / 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    options = ['/nologo', '/target:winexe', '/platform:x64', '/optimize+', '/codepage:65001',
               '/out:Continuum.exe', '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll',
               '/r:System.Web.Extensions.dll', '/r:Microsoft.Web.WebView2.Core.dll',
               '/r:Microsoft.Web.WebView2.WinForms.dll', str(HERE / 'Continuum.cs')]
    if probe:
        options += ['/define:VERIFY', str(HERE / 'WindowProbe.cs')]
    # Package the existing Windows mark without converting the source artwork.
    with TemporaryDirectory() as temp:
        icon = Path(temp) / 'Continuum.ico'
        png = base64.b64decode(brand_assets.FOLDER_ICON)
        icon.write_bytes(struct.pack('<HHHBBBBHHII', 0, 1, 1, 48, 48, 0, 0, 1, 32, len(png), 22) + png)
        subprocess.run([csc, *options, '/win32icon:' + str(icon)], cwd=output, check=True, timeout=60)
    files = list(portable.payloads()) + list(COMPONENTS.values()) + ['Continuum.exe']
    checks = {name:sha256((output / name).read_bytes()).hexdigest() for name in sorted(files)}
    manifest = 'WINDOWS-SHA256.json'
    (output / manifest).write_text(json.dumps(checks, sort_keys=True, indent=2), encoding='utf8')
    return files + [manifest]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('sdk', type=Path, help='Microsoft.Web.WebView2 ' + SDK + ' NuGet package')
    args = cli.parse_args()
    dist = ROOT / 'dist'
    dist.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=dist) as tmp:
        source = Path(tmp) / 'bundle'
        names = assemble(args.sdk, source)
        stream = BytesIO()
        with ZipFile(stream, 'w', compression=ZIP_DEFLATED) as archive:
            for name in sorted(names):
                archive.write(source / name, name)
        with ZipFile(stream) as archive:
            if archive.testzip() or set(archive.namelist()) != set(names) or any(
                    archive.read(n) != (source / n).read_bytes() for n in names):
                raise ValueError('桌面包回读失败。')
        raw = stream.getvalue()
        digest = sha256(raw).hexdigest()
        target = dist / ('Continuum-1.4-x64-' + digest[:12])
        archive_path = target.with_name(target.name + '.zip')
        with archive_path.open('xb') as out:
            out.write(raw)
        with ZipFile(archive_path) as archive:
            target.mkdir()
            archive.extractall(target)
        print(target, len(names), digest)


if __name__ == '__main__':
    main()
