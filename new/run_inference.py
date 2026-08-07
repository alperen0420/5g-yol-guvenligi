"""5G & Yapay Zeka ile Akilli Yol Guvenligi — tek komut cikarim girisi.

Kullanim (tek video):
  python run_inference.py --input video.mp4 --output-dir out/

Kullanim (klasordeki tum videolar):
  python run_inference.py --input videolar/ --output-dir out/

Cikti (video basina bir klasor):
  out/<video_adi>/events.jsonl        olay kayitlari (zaman, track, bbox, davranis, derived_labels, confidence)
  out/<video_adi>/evidence.jsonl      kanit kayitlari (bbox'lar, skorlar, aciklama etiketleri)
  out/<video_adi>/annotated.mp4       gorsel kanit videosu
  out/<video_adi>/speed_metrics.jsonl hiz zaman serisi (plaka-metrik / gate, fail-closed durumlar)
  out/<video_adi>/trajectory_metrics.jsonl, fatigue_metrics.jsonl, scene_geometry.json

Alan tanimlari icin docs/OUTPUT_SCHEMA.md dosyasina bakiniz.
Model agirliklari eksikse: python scripts/manage-weights.py download --repo <kullanici/depo>
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv"}


def preflight(config_path: Path) -> list[str]:
    """Eksik agirlik/bagimlilik listesi dondurur; bos liste = hazir."""
    problems: list[str] = []
    manifest_path = ROOT / "weights_manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest["files"]:
            dest = entry["dest"]
            if dest.startswith("{CLIP_CACHE}/"):
                path = Path.home() / ".cache" / "clip" / dest.split("/", 1)[1]
            else:
                path = ROOT / dest
            if not path.exists():
                problems.append(f"agirlik eksik: {dest}")
    else:
        problems.append("weights_manifest.json bulunamadi (paket eksik kopyalanmis olabilir)")
    if not config_path.exists():
        problems.append(f"config bulunamadi: {config_path}")
    # find_spec ile yalniz VARLIK kontrolu yapilir; modul calistirilmaz. Bu kasitli:
    # sixdrepnet gibi paketler import sirasinda kendi dizinlerinin sys.path'te
    # olmasini bekler; erken duz import sys.modules'a yanlis 'utils' baglar ve
    # pipeline icindeki dogru importu zehirler.
    import importlib.util

    for module, hint in [
        ("torch", "pip install torch (GPU icin README'deki CUDA komutu)"),
        ("ultralytics", "pip install -r requirements-dev.txt"),
        ("cv2", "pip install -r requirements-dev.txt"),
        ("insightface", "pip install -r requirements-dev.txt"),
        ("mediapipe", "pip install -r requirements-dev.txt"),
        ("sixdrepnet", "pip install -r requirements-dev.txt"),
        ("onnx_ocr", "pip install -r requirements-dev.txt"),
    ]:
        try:
            spec = importlib.util.find_spec(module)
        except (ModuleNotFoundError, ValueError):
            spec = None
        if spec is None:
            problems.append(f"bagimlilik eksik: {module} ({hint})")
    return problems


def collect_videos(input_path: Path) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    if input_path.is_dir():
        videos = sorted(
            p for p in input_path.iterdir() if p.suffix.lower() in VIDEO_EXTENSIONS
        )
        if not videos:
            print(f"Hata: {input_path} icinde video bulunamadi ({'/'.join(sorted(VIDEO_EXTENSIONS))})")
            sys.exit(2)
        return videos
    print(f"Hata: girdi bulunamadi: {input_path}")
    sys.exit(2)


def summarize(output_dir: Path) -> str:
    events_path = output_dir / "events.jsonl"
    if not events_path.exists():
        return "  (events.jsonl uretilmedi)"
    rows = [json.loads(line) for line in events_path.open(encoding="utf-8")]
    labels: Counter[str] = Counter()
    plates: Counter[str] = Counter()
    speeds: list[float] = []
    for event in rows:
        for label in event.get("derived_labels") or []:
            if label.startswith("speed_kmh:"):
                speeds.append(float(label.split(":", 1)[1]))
                labels["speed_kmh"] += 1
            elif label.startswith("cabin:"):
                labels["cabin:*"] += 1
            else:
                labels[label] += 1
        if event.get("plate_text"):
            plates[event["plate_text"]] += 1
    lines = [f"  olay satiri: {len(rows)}"]
    interesting = {k: v for k, v in labels.items() if k not in {"normal"}}
    if interesting:
        lines.append("  etiketler: " + ", ".join(f"{k}={v}" for k, v in sorted(interesting.items(), key=lambda kv: -kv[1])))
    if plates:
        text, count = plates.most_common(1)[0]
        lines.append(f"  dominant plaka: {text} ({count} kare)")
    if speeds:
        speeds_sorted = sorted(speeds)
        median = speeds_sorted[len(speeds_sorted) // 2]
        lines.append(f"  hiz: medyan {median:.1f} km/h, maks {max(speeds):.1f} km/h ({len(speeds)} kare)")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--input", required=True, help="Video dosyasi veya video klasoru")
    parser.add_argument("--output-dir", default="out", help="Cikti klasoru (varsayilan: out/)")
    parser.add_argument("--config", default=str(ROOT / "configs" / "runtime.yaml"))
    parser.add_argument(
        "--calibration",
        choices=["blocking", "async", "none"],
        default="none",
        help=(
            "Sahne kalibrasyonu modu. Varsayilan 'none': hiz yalnizca plaka-metrik "
            "yontemiyle olculur (kamera-bagimsiz, fail-closed); vanishing-point/serit "
            "kalibrasyonu calismaz. blocking=VP sahne kalibrasyonu (eski), async=canli akis."
        ),
    )
    parser.add_argument("--skip-preflight", action="store_true", help="Agirlik/bagimlilik on kontrolunu atla")
    args = parser.parse_args()

    config_path = Path(args.config)
    if not args.skip_preflight:
        problems = preflight(config_path)
        if problems:
            print("ON KONTROL BASARISIZ:")
            for problem in problems:
                print(f"  - {problem}")
            print("\nKurulum adimlari icin README.md dosyasina bakiniz.")
            sys.exit(2)

    from pipeline.runtime.offline_runner import run_offline_pipeline

    videos = collect_videos(Path(args.input))
    output_root = Path(args.output_dir)
    print(f"{len(videos)} video islenecek; cikti: {output_root.resolve()}\n")
    failures = 0
    for video in videos:
        out_dir = output_root / video.stem
        print(f"=== {video.name} ===")
        started = time.time()
        try:
            run_offline_pipeline(
                input_path=video,
                config_path=config_path,
                output_dir=out_dir,
                calibration_mode=args.calibration,
            )
        except Exception as exc:  # noqa: BLE001 - tek video hatasi digerlerini durdurmasin
            failures += 1
            print(f"  HATA: {type(exc).__name__}: {exc}")
            continue
        elapsed = time.time() - started
        print(summarize(out_dir))
        print(f"  sure: {elapsed:.1f}s\n")
    if failures:
        print(f"{failures} video islenemedi.")
        sys.exit(1)
    print("Tamamlandi.")


if __name__ == "__main__":
    main()
