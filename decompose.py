"""Optional single-image input via a local See-through checkout and NF4 weights."""

import os
from pathlib import Path
import subprocess


def decompose(image: Path, dest: Path, repo: Path, models: Path, python: Path) -> Path:
    image = image.resolve(strict=True)
    dest = dest.resolve()
    repo = repo.resolve(strict=True)
    script = repo / "inference/scripts/inference_psd_quantized.py"
    layer = models / "seethroughv0.0.2_layerdiff3d_nf4"
    depth = models / "seethroughv0.0.1_marigold_nf4"
    for path in (script, layer, depth, python):
        if not path.exists():
            raise FileNotFoundError(path)
    dest.mkdir(parents=True, exist_ok=False)
    cmd = [
        str(python.resolve()),
        "-X",
        "utf8",
        "-u",
        str(script),
        "--srcp",
        str(image),
        "--save_dir",
        str(dest),
        "--resolution",
        "1280",
        "--resolution_depth",
        "768",
        "--num_inference_steps",
        "30",
        "--seed",
        "42",
        "--no_group_offload",
        "--tblr_split",
        "--save_to_psd",
        "--repo_id_layerdiff",
        str(layer.resolve()),
        "--repo_id_depth",
        str(depth.resolve()),
    ]
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONUTF8": "1"}
    subprocess.run(cmd, cwd=repo, env=env, check=True)
    psd = dest / (image.stem + ".psd")
    for path in (psd, psd.with_suffix(".psd.json")):
        if not path.is_file():
            raise FileNotFoundError(f"See-through did not produce {path}")
    return psd
