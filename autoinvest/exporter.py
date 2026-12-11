"""Excel adapter uses the installed Codex artifact runtime; Python owns all values."""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def export_xlsx(report, destination, preview_dir=None):
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError("不覆盖已有Excel，请使用新文件名")
    bundle = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node"
    node = Path(os.environ.get("AUTOINVEST_NODE", bundle / "bin/node"))
    modules = Path(os.environ.get("AUTOINVEST_NODE_MODULES", bundle / "node_modules"))
    if not node.is_file() or not (modules / "@oai/artifact-tool").exists():
        raise RuntimeError("Excel导出引擎不可用；配置 AUTOINVEST_NODE 和 AUTOINVEST_NODE_MODULES。行情/网页不受影响。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="autoinvest-export-") as directory:
        temp = Path(directory)
        (temp / "node_modules").symlink_to(modules, target_is_directory=True)
        shutil.copyfile(Path(__file__).with_name("export.mjs"), temp / "export.mjs")
        (temp / "report.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        args = [str(node), str(temp / "export.mjs"), str(temp / "report.json"), str(temp / "export.xlsx")]
        if preview_dir:
            args.append(str(Path(preview_dir).resolve()))
        result = subprocess.run(args, capture_output=True, text=True, timeout=180)
        if result.returncode:
            raise RuntimeError("Excel导出失败: " + result.stderr[-1800:])
        # Exclusive destination creation prevents accidental replacement of user originals.
        with destination.open("xb") as target, (temp / "export.xlsx").open("rb") as source:
            shutil.copyfileobj(source, target)
    return destination
