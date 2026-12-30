"""Rebuild the standalone DAP adapter with Git, .NET SDK 10.0.405 and locked dependencies."""
import argparse
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
REVISION = "216376bccc1f949d5b6d8eb968faf29aff5adfa3"
REMOTE = "https://github.com/yellow-hammer/onec-debug-adapter.git"


def build(dotnet, source, output):
    def run(*args):
        subprocess.run(args, cwd=repo, check=True)

    with tempfile.TemporaryDirectory(prefix="debug-build-", ignore_cleanup_errors=True) as tmp:
        repo = Path(tmp)
        run("git","init","-q")
        run("git","fetch","--depth=1",REMOTE,REVISION)
        run("git","checkout","--detach",REVISION)
        run("git","apply",ROOT/"dispatcher.patch")
        shutil.copyfile(ROOT/"packages.lock.json",repo/"packages.lock.json")
        (repo/"global.json").write_text('{"sdk":{"version":"10.0.405","rollForward":"disable"}}',encoding="utf-8")
        run(dotnet,"publish","onec-debug-adapter.csproj","-c","Release","-r","win-x64","--self-contained","true",
            "-p:RestoreLockedMode=true","-p:DebugType=None",f"-p:PathMap={repo}=/_/adapter","-p:PublishSingleFile=true","-p:IncludeNativeLibrariesForSelfExtract=true",
            "-p:EnableCompressionInSingleFile=true",*(["--source",source.resolve()] if source else []),"-o",repo/"out")
        shutil.copyfile(repo/"out/OnecDebugAdapter.exe",output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dotnet",default="dotnet")
    parser.add_argument("--source",type=Path,help="Optional local NuGet directory")
    parser.add_argument("--output",type=Path,default=ROOT.parent/"webapp/OnecDebugAdapter.exe")
    options = parser.parse_args()
    build(shutil.which(options.dotnet) or options.dotnet, options.source, options.output)
