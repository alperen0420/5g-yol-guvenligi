"""Model agirliklarini yonetir: manifest olusturma, dogrulama ve indirme.

Kullanim:
  python scripts/manage-weights.py build              # (gelistirici) lokal dosyalardan weights_manifest.json uretir
  python scripts/manage-weights.py verify             # manifestteki dosyalarin varligini + sha256'sini dogrular
  python scripts/manage-weights.py download           # eksik dosyalari Hugging Face deposundan indirir
  python scripts/manage-weights.py download --repo <kullanici/depo>   # manifest disinda depo belirtmek icin

Manifestteki `dest` alani proje kokune goreli yoldur. Ozel hedefler:
  {CLIP_CACHE}/...  -> kullanicinin CLIP onbellegi (~/.cache/clip); YOLO-World'un
                       ilk calistirmada internetten indirmesini onlemek icin onceden konur.
Hugging Face deposundaki dosya yolu `repo_path` alanindadir (depoda weights/ oneki ile tutulur).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = ROOT / "weights_manifest.json"

# Canonical runtime'in yukledigi dosyalar (configs/runtime.yaml ile esli).
# road_geometry/yolopv2.pt bilerek yok: canonical bundle onu yuklemiyor.
REQUIRED_FILES = [
    "yolov8s.pt",
    "yolov8s-world.pt",
    "artifacts/models/plate_detector/ready/license_plate_yolov11s_morsetechlab.pt",
    "artifacts/models/driver_anchor/insightface/models/buffalo_l/det_10g.onnx",
    "artifacts/models/driver_anchor/yolo_face/yolov10l-face/model.pt",
    "artifacts/models/phone_detector/ultralytics/yolo26m.pt",
    "artifacts/models/pose/yolo11n-pose.pt",
    "artifacts/models/cigarette_detector/local/cigarette_full_clean_gpu_best.pt",
    "artifacts/models/fatigue/mediapipe/face_landmarker.task",
    "artifacts/models/driver_action_classifier/statefarm_mobilenetv3_small/best.pth",
    "artifacts/models/vehicle_color_classifier/yolov8n_cls_v1/best.pt",
    "artifacts/models/vehicle_type_classifier/jordo23/vehicle_classifier.pth",
    "artifacts/models/vehicle_type_classifier/jordo23/class_mapping.csv",
    "artifacts/models/ocr/paddle/ch_PP-OCRv5_server_det.onnx",
    "artifacts/models/ocr/paddle/ch_PP-OCRv5_rec_server_infer.onnx",
    "artifacts/models/ocr/paddle/ppocrv5_dict.txt",
    "artifacts/models/face_orientation/6DRepNet_300W_LP_AFLW2000.pth",
    "artifacts/models/weather_classifier/open_road_weather_v1/best.pt",
    "artifacts/models/seatbelt_classifier/combined_yolov8n_cls/best.pt",
    "artifacts/models/seatbelt_selector/public40_selector_v1/models/seatbelt_classifier/public_yolov8n_cls_40/best.pt",
    "artifacts/models/super_resolution/realesr-general-x4v3.pth",
    "{CLIP_CACHE}/ViT-B-32.pt",
]

DEFAULT_HF_REPO = "5g-guvenlik/5g-yol-guvenligi"
# Manifest'te depo henuz ayarlanmadiginda kullanilan sentinel (guard kontrolu icin).
UNSET_HF_REPO = "REPLACE_WITH_TEAM_HF_REPO"


def resolve_dest(dest: str) -> Path:
    if dest.startswith("{CLIP_CACHE}/"):
        return Path.home() / ".cache" / "clip" / dest.split("/", 1)[1]
    return ROOT / dest


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def cmd_build() -> int:
    files = []
    missing = []
    for dest in REQUIRED_FILES:
        path = resolve_dest(dest)
        if not path.exists():
            missing.append(dest)
            continue
        files.append(
            {
                "dest": dest,
                "repo_path": "weights/" + dest.replace("{CLIP_CACHE}/", "clip/"),
                "bytes": path.stat().st_size,
                "sha256": sha256_of(path),
            }
        )
        print(f"hashed {dest} ({path.stat().st_size/1e6:.1f} MB)")
    if missing:
        print("EKSIK DOSYALAR (manifest'e yazilmadi):")
        for dest in missing:
            print(f"  - {dest}")
        return 1
    MANIFEST_PATH.write_text(
        json.dumps({"hf_repo": DEFAULT_HF_REPO, "files": files}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    total = sum(f["bytes"] for f in files)
    print(f"\nweights_manifest.json yazildi: {len(files)} dosya, toplam {total/1e6:.0f} MB")
    return 0


def load_manifest() -> dict:
    if not MANIFEST_PATH.exists():
        print("weights_manifest.json bulunamadi. Once 'build' calistirilmali (gelistirici adimi).")
        sys.exit(2)
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def cmd_verify(check_hash: bool = True) -> int:
    manifest = load_manifest()
    bad = 0
    for entry in manifest["files"]:
        path = resolve_dest(entry["dest"])
        if not path.exists():
            print(f"EKSIK   {entry['dest']}")
            bad += 1
            continue
        if path.stat().st_size != entry["bytes"]:
            print(f"BOYUT   {entry['dest']} (beklenen {entry['bytes']}, bulunan {path.stat().st_size})")
            bad += 1
            continue
        if check_hash and sha256_of(path) != entry["sha256"]:
            print(f"SHA256  {entry['dest']} uyusmuyor")
            bad += 1
            continue
        print(f"OK      {entry['dest']}")
    if bad:
        print(f"\n{bad} dosya sorunlu. Indirmek icin: python scripts/manage-weights.py download")
        return 1
    print("\nTum agirliklar dogrulandi.")
    return 0


def cmd_download(repo_override: str | None) -> int:
    manifest = load_manifest()
    repo_id = repo_override or manifest.get("hf_repo") or DEFAULT_HF_REPO
    if not repo_id or repo_id == UNSET_HF_REPO:
        print("Hata: Hugging Face depo adi ayarlanmamis.")
        print("  python scripts/manage-weights.py download --repo <kullanici/depo>")
        return 2
    try:
        from huggingface_hub import hf_hub_download
    except ModuleNotFoundError:
        print("huggingface_hub eksik: pip install huggingface_hub")
        return 2
    failures = 0
    for entry in manifest["files"]:
        dest = resolve_dest(entry["dest"])
        if dest.exists() and dest.stat().st_size == entry["bytes"] and sha256_of(dest) == entry["sha256"]:
            print(f"var     {entry['dest']}")
            continue
        print(f"indir   {entry['dest']}  <- {repo_id}/{entry['repo_path']}")
        try:
            cached = hf_hub_download(repo_id=repo_id, filename=entry["repo_path"])
        except Exception as exc:  # noqa: BLE001
            print(f"  HATA: {exc}")
            failures += 1
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cached, dest)
        if sha256_of(dest) != entry["sha256"]:
            print("  HATA: sha256 dogrulamasi basarisiz")
            failures += 1
    if failures:
        print(f"\n{failures} dosya indirilemedi.")
        return 1
    print("\nTum agirliklar hazir.")
    return 0


def cmd_upload(repo_id: str | None, token: str | None, private: bool) -> int:
    manifest = load_manifest()
    repo_id = repo_id or manifest.get("hf_repo") or DEFAULT_HF_REPO
    if not repo_id or repo_id == UNSET_HF_REPO:
        print("Hata: Hugging Face depo adi gerekli.")
        print("  python scripts/manage-weights.py upload --repo <kullanici/depo> [--token <hf_token>] [--private]")
        return 2
    try:
        from huggingface_hub import HfApi
    except ModuleNotFoundError:
        print("huggingface_hub eksik: pip install huggingface_hub")
        return 2
    # Once tum dosyalar yerelde tam mi (eksikse hic yuklemeye baslamayalim).
    for entry in manifest["files"]:
        path = resolve_dest(entry["dest"])
        if not path.exists() or path.stat().st_size != entry["bytes"]:
            print(f"EKSIK/BOZUK yerel dosya: {entry['dest']} - yukleme iptal.")
            return 1
    api = HfApi(token=token)
    api.create_repo(repo_id=repo_id, repo_type="model", private=private, exist_ok=True)
    print(f"depo hazir: {repo_id} (private={private})")
    for entry in manifest["files"]:
        path = resolve_dest(entry["dest"])
        print(f"yukle   {entry['dest']} -> {entry['repo_path']} ({entry['bytes']/1e6:.1f} MB)")
        api.upload_file(
            path_or_fileobj=str(path),
            path_in_repo=entry["repo_path"],
            repo_id=repo_id,
            repo_type="model",
        )
    if manifest.get("hf_repo") != repo_id:
        manifest["hf_repo"] = repo_id
        MANIFEST_PATH.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"manifest guncellendi: hf_repo = {repo_id}")
    print(f"\nTum agirliklar yuklendi. Indirme: python scripts/manage-weights.py download")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build")
    verify_parser = sub.add_parser("verify")
    verify_parser.add_argument("--no-hash", action="store_true", help="sha256 kontrolunu atla (hizli)")
    download_parser = sub.add_parser("download")
    download_parser.add_argument("--repo", help="Hugging Face depo adi (kullanici/depo)")
    upload_parser = sub.add_parser("upload")
    upload_parser.add_argument("--repo", help="Hugging Face depo adi (kullanici/depo)")
    upload_parser.add_argument("--token", help="HF write token (yoksa HF_TOKEN ortam degiskeni / kayitli login kullanilir)")
    upload_parser.add_argument("--private", action="store_true", help="Depoyu private olustur")
    args = parser.parse_args()
    if args.command == "build":
        sys.exit(cmd_build())
    elif args.command == "verify":
        sys.exit(cmd_verify(check_hash=not args.no_hash))
    elif args.command == "download":
        sys.exit(cmd_download(args.repo))
    elif args.command == "upload":
        sys.exit(cmd_upload(args.repo, args.token, args.private))


if __name__ == "__main__":
    main()
